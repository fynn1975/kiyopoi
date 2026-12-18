import getpass
import grp
import os
import pwd
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path
from typing import Callable

from config import defaults
from core import confirmation
from core import executor
from core import persistence


# System file paths (module-level constants for testability)
PASSWD_FILE = Path("/etc/passwd")
SHADOW_FILE = Path("/etc/shadow")
GROUP_FILE = Path("/etc/group")


# --- Shared helpers ---

def list_users():
    """Return list of pwd entries for non-root users with home in USER_HOME_PREFIXES, sorted by UID."""
    users = []
    for entry in pwd.getpwall():
        if entry.pw_uid == 0:
            continue
        if any(entry.pw_dir.startswith(prefix) for prefix in defaults.USER_HOME_PREFIXES):
            users.append(entry)
    users.sort(key=lambda e: e.pw_uid)
    return users


def get_groups(pw_entry):
    """Return supplementary group names for a user (excluding primary group), in /etc/group order."""
    groups = []
    for group in grp.getgrall():
        if group.gr_gid == pw_entry.pw_gid:
            continue
        if pw_entry.pw_name in group.gr_mem:
            groups.append(group.gr_name)
    return groups


def get_password_state(username):
    """Parse /etc/shadow field 2 and return state string."""
    try:
        content = SHADOW_FILE.read_text()
    except OSError:
        return "unknown"

    for line in content.splitlines():
        if not line:
            continue
        parts = line.split(":")
        if len(parts) < 2:
            continue
        if parts[0] == username:
            hash_field = parts[1]
            if not hash_field:
                return "none"
            if hash_field.startswith("$"):
                return "configured"
            if hash_field in ("!", "*", "!!") or hash_field.startswith("!"):
                return "locked"
            return "unknown"
    return "unknown"


def verify_password(username, password):
    """Verify a password against the stored hash. Returns True/False or None on sys error."""
    try:
        content = SHADOW_FILE.read_text()
    except OSError:
        return None

    stored_hash = None
    for line in content.splitlines():
        if not line:
            continue
        parts = line.split(":")
        if len(parts) < 2:
            continue
        if parts[0] == username:
            stored_hash = parts[1]
            break

    if not stored_hash or not stored_hash.startswith("$"):
        return False

    # Try crypt module first
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import crypt
        computed = crypt.crypt(password, stored_hash)
        return computed == stored_hash
    except ImportError:
        pass

    # Fallback to libc crypt via ctypes
    try:
        from ctypes import CDLL, c_char_p
        libc = CDLL(None)
        libc.crypt.argtypes = [c_char_p, c_char_p]
        libc.crypt.restype = c_char_p
        computed = libc.crypt(password.encode(), stored_hash.encode())
        if computed:
            return computed.decode() == stored_hash
    except Exception:
        pass

    return None


def set_password(username, password):
    """Set password using chpasswd -c sha512 via stdin. Returns (ok, error_text)."""
    try:
        result = subprocess.run(
            ["chpasswd", "-c", "sha512"],
            input=f"{username}:{password}\n",
            capture_output=True,
            text=True,
            timeout=defaults.COMMAND_TIMEOUT,
            check=False,
        )
    except FileNotFoundError:
        return False, "chpasswd command not found"
    except subprocess.TimeoutExpired:
        return False, "chpasswd timed out"

    if result.returncode != 0:
        stderr = result.stderr.strip() if result.stderr else "(no stderr)"
        return False, stderr
    return True, ""


def get_invoking_user():
    """Return the non-root username that invoked the command, or None."""
    for env_var in ("SUDO_USER", "DOAS_USER"):
        val = os.environ.get(env_var)
        if val and val != "root":
            return val
    try:
        login = os.getlogin()
        if login != "root":
            return login
    except OSError:
        pass
    try:
        entry = pwd.getpwuid(os.getuid())
        if entry.pw_name != "root":
            return entry.pw_name
    except KeyError:
        pass
    return None


def _rewrite_file(path, transform):
    """Atomically rewrite a file using a transform function (lines -> new_lines)."""
    path = Path(path)
    lines = path.read_text().splitlines(keepends=True)
    new_lines = transform(lines)

    # Write to temp file in same directory
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w") as f:
            f.writelines(new_lines)
        # Copy mode and ownership
        stat = path.stat()
        os.chmod(tmp_path, stat.st_mode)
        os.chown(tmp_path, stat.st_uid, stat.st_gid)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


# --- Status (default behavior) ---

def status():
    """Show all managed users."""
    users = list_users()
    if not users:
        print("No users found.")
        return 0

    print()
    for i, user in enumerate(users):
        if i > 0:
            print()
        groups = get_groups(user)
        groups_str = ", ".join(groups) if groups else "-"
        print(f"Username : {user.pw_name}")
        print(f"UID      : {user.pw_uid}")
        print(f"GID      : {user.pw_gid}")
        print(f"Home     : {user.pw_dir}")
        print(f"Shell    : {user.pw_shell}")
        print(f"Groups   : {groups_str}")
    return 0


# --- Password change ---

def change_password():
    """Change password for a user."""
    return _change_password_interactive()


def _change_password_interactive(target=None, log_name="user-password"):
    """Internal helper for password change logic.
    
    Args:
        target: Username to change password for. If None, prompt interactively.
        log_name: Log name for persistence.
    Returns:
        0 on success, 1 on failure.
    """
    if not executor.require_root():
        return 1

    users = list_users()
    user_names = [u.pw_name for u in users]

    # Determine target user
    if target is None:
        invoking = get_invoking_user()
        if invoking and invoking in user_names:
            target = invoking
            print()
            print(f"Username         : {target}")
        else:
            try:
                print()
                target = input("Username         : ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nConfiguration aborted.")
                return 1
            if not target:
                print("Error: Username cannot be empty.")
                return 1
            if target not in user_names:
                print(f"Error: User '{target}' not found.")
                return 1

    # Check password state
    state = get_password_state(target)

    # Old password prompt (only if configured)
    old_password = None
    if state == "configured":
        try:
            old_password = getpass.getpass("Old password     : ")
        except (EOFError, KeyboardInterrupt):
            print("\nConfiguration aborted.")
            return 1
        if old_password is None:
            print("\nConfiguration aborted.")
            return 1

    # New password
    try:
        new_password = getpass.getpass("New password     : ")
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1
    if new_password is None:
        print("\nConfiguration aborted.")
        return 1

    # Confirm password
    try:
        confirm_password = getpass.getpass("Confirm password : ")
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1
    if confirm_password is None:
        print("\nConfiguration aborted.")
        return 1

    # Validation
    if state == "configured":
        if old_password is None:
            print("Error: Old password is required.")
            return 1
        verified = verify_password(target, old_password)
        if verified is None:
            print("Error: Cannot verify the old password on this system.")
            return 1
        if not verified:
            print("Error: Old password is incorrect.")
            return 1

    if not new_password:
        print("Error: Password cannot be empty.")
        return 1

    if "\n" in new_password or "\r" in new_password or "\0" in new_password:
        print("Error: Password contains invalid characters.")
        return 1

    if new_password != confirm_password:
        print("Error: Passwords do not match.")
        return 1

    print()
    if not confirmation.confirm():
        print("Configuration aborted.")
        return 1

    # Snapshot shadow file
    shadow_snapshot = persistence.snapshot(SHADOW_FILE)

    def apply():
        ok, err = set_password(target, new_password)
        if not ok:
            raise RuntimeError(f"Failed to set password: {err}")

    def revert():
        persistence.restore(shadow_snapshot)

    success = persistence.apply_and_save(
        log_name,
        apply,
        revert,
        confirmed=True,
    )
    return 0 if success else 1


# --- Config (add/rename/delete) ---

def config():
    """User configuration menu: add, rename, delete."""
    if not executor.require_root():
        return 1

    print()
    print("  [1] Add a user")
    print("  [2] Rename a user")
    print("  [3] Delete a user")
    try:
        choice = input("Select an option: (1) ").strip() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    if choice == "1":
        return _add_user()
    elif choice == "2":
        return _rename_user()
    elif choice == "3":
        return _delete_user()
    else:
        print("Error: Invalid option.")
        return 1


def _add_user():
    """Add a new user."""
    # Prompts
    try:
        username = input("Username         : ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1

    if not username:
        print("Error: Username cannot be empty.")
        return 1

    if not defaults.USERNAME_REGEX.match(username):
        print("Error: Invalid username.")
        print("Use lowercase letters, digits, '_' and '-' (max 32 characters).")
        return 1

    # Check if user exists in passwd or group
    try:
        pwd.getpwnam(username)
        print(f"Error: User '{username}' already exists.")
        return 1
    except KeyError:
        pass

    try:
        grp.getgrnam(username)
        print(f"Error: User '{username}' already exists.")
        return 1
    except KeyError:
        pass

    # Check home directory
    home_path = Path(f"/home/{username}")
    if home_path.exists():
        print(f"Error: Home directory '/home/{username}' already exists.")
        return 1

    # Password
    try:
        password = getpass.getpass("Password         : ")
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1
    if password is None:
        print("\nConfiguration aborted.")
        return 1

    try:
        confirm = getpass.getpass("Confirm password : ")
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1
    if confirm is None:
        print("\nConfiguration aborted.")
        return 1

    if not password:
        print("Error: Password cannot be empty.")
        return 1

    if "\n" in password or "\r" in password or "\0" in password:
        print("Error: Password contains invalid characters.")
        return 1

    if password != confirm:
        print("Error: Passwords do not match.")
        return 1

    if shutil.which("adduser") is None:
        print("Error: adduser command not found.")
        return 1

    print()
    if not confirmation.confirm():
        print("Configuration aborted.")
        return 1

    # Snapshot files
    snapshots = persistence.snapshot(PASSWD_FILE, SHADOW_FILE, GROUP_FILE)
    home_created = False
    home_included = False

    def apply():
        nonlocal home_created, home_included

        # Create user with adduser
        # -D: no password, -s: shell, -h: home
        executor.run("adduser", "-D", "-s", defaults.DEFAULT_USER_SHELL, "-h", f"/home/{username}", username)
        home_created = True

        # Set password
        ok, err = set_password(username, password)
        if not ok:
            raise RuntimeError(f"Failed to set password: {err}")

        # Add to default groups
        for group in defaults.DEFAULT_USER_GROUPS:
            try:
                grp.getgrnam(group)
            except KeyError:
                # Log warning but continue
                print(f"Warning: Group '{group}' does not exist, skipping.")
                continue
            try:
                executor.run("adduser", username, group)
            except executor.CommandError as e:
                print(f"Warning: Failed to add user to group '{group}': {e.stderr}")

        # Persist home directory via lbu include
        persistence.ensure_lbu_include(f"/home/{username}")
        home_included = True

    def revert():
        nonlocal home_created, home_included
        # Restore passwd, shadow, group
        persistence.restore(snapshots)
        # Remove home if created
        if home_created and home_path.exists():
            shutil.rmtree(home_path, ignore_errors=True)
        # Remove lbu include if added
        if home_included:
            _lbu_include_remove(f"/home/{username}")

    success = persistence.apply_and_save(
        "user-config",
        apply,
        revert,
        confirmed=True,
    )
    return 0 if success else 1


def _rename_user():
    """Rename an existing user."""
    users = list_users()
    user_names = [u.pw_name for u in users]

    try:
        old_name = input("Current username : ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1

    if not old_name:
        print("Error: Username cannot be empty.")
        return 1

    if old_name not in user_names:
        print(f"Error: User '{old_name}' not found.")
        return 1

    # Prevent renaming the invoking user
    invoking = get_invoking_user()
    if invoking and invoking == old_name:
        print("Error: Cannot rename the user currently in use.")
        return 1

    try:
        new_name = input("New username     : ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1

    if not new_name:
        print("Error: Username cannot be empty.")
        return 1

    if not defaults.USERNAME_REGEX.match(new_name):
        print("Error: Invalid username.")
        print("Use lowercase letters, digits, '_' and '-' (max 32 characters).")
        return 1

    if old_name == new_name:
        print("Error: New username is the same as current.")
        return 1

    # Check if new name exists
    try:
        pwd.getpwnam(new_name)
        print(f"Error: User '{new_name}' already exists.")
        return 1
    except KeyError:
        pass

    try:
        grp.getgrnam(new_name)
        print(f"Error: User '{new_name}' already exists.")
        return 1
    except KeyError:
        pass

    # Get old user entry for home path
    old_entry = pwd.getpwnam(old_name)
    old_home = Path(old_entry.pw_dir)
    # Determine new home path
    new_home = old_home
    if str(old_home).startswith("/home/"):
        new_home = Path(f"/home/{new_name}")
    elif str(old_home).startswith("/var/home/"):
        new_home = Path(f"/var/home/{new_name}")

    if new_home != old_home and new_home.exists():
        print(f"Error: Home directory '{new_home}' already exists.")
        return 1

    # Check for references in config files (non-blocking warning)
    _check_config_references(old_name)

    print()
    if not confirmation.confirm():
        print("Configuration aborted.")
        return 1

    # Snapshot files
    snapshots = persistence.snapshot(PASSWD_FILE, SHADOW_FILE, GROUP_FILE)
    home_renamed = False
    old_home_included = False
    new_home_included = False

    def apply():
        nonlocal home_renamed, old_home_included, new_home_included

        # /etc/passwd: replace username (field 1) and home (field 6) if it matches pattern
        def transform_passwd(lines):
            new_lines = []
            for line in lines:
                parts = line.rstrip("\n").split(":")
                if len(parts) >= 7 and parts[0] == old_name:
                    parts[0] = new_name
                    # Update home directory if it matches the old pattern
                    if parts[5] == str(old_home):
                        parts[5] = str(new_home)
                    line = ":".join(parts) + "\n"
                new_lines.append(line)
            return new_lines

        _rewrite_file(PASSWD_FILE, transform_passwd)

        # /etc/shadow: replace username (field 1)
        def transform_shadow(lines):
            new_lines = []
            for line in lines:
                parts = line.rstrip("\n").split(":")
                if len(parts) >= 2 and parts[0] == old_name:
                    parts[0] = new_name
                    line = ":".join(parts) + "\n"
                new_lines.append(line)
            return new_lines

        _rewrite_file(SHADOW_FILE, transform_shadow)

        # /etc/group: replace username in member lists (field 4), and rename group if it matches
        def transform_group(lines):
            new_lines = []
            for line in lines:
                parts = line.rstrip("\n").split(":")
                if len(parts) >= 4:
                    # Replace in members (field 4)
                    members = parts[3].split(",") if parts[3] else []
                    new_members = [new_name if m == old_name else m for m in members]
                    parts[3] = ",".join(new_members)
                    # Rename group if it's the user's primary group and new name doesn't exist as group
                    if parts[0] == old_name:
                        try:
                            grp.getgrnam(new_name)
                        except KeyError:
                            parts[0] = new_name
                line = ":".join(parts) + "\n"
                new_lines.append(line)
            return new_lines

        _rewrite_file(GROUP_FILE, transform_group)

        # Rename home directory if changed
        if new_home != old_home and old_home.exists():
            old_home.rename(new_home)
            home_renamed = True

        # Update lbu include list
        old_include = str(old_home)
        new_include = str(new_home)
        # Check if old home was included
        include_file = Path("/etc/lbu/include")
        if include_file.exists():
            included = set(line.strip() for line in include_file.read_text().splitlines() if line.strip())
            if old_include in included:
                old_home_included = True
                # Remove old, add new
                included.discard(old_include)
                included.add(new_include)
                include_file.write_text("\n".join(sorted(included)) + "\n")
                new_home_included = True

    def revert():
        nonlocal home_renamed, old_home_included, new_home_included
        persistence.restore(snapshots)
        # Revert home rename
        if home_renamed and new_home.exists():
            new_home.rename(old_home)
        # Revert lbu include
        if old_home_included:
            include_file = Path("/etc/lbu/include")
            if include_file.exists():
                included = set(line.strip() for line in include_file.read_text().splitlines() if line.strip())
                included.discard(new_include)
                included.add(old_include)
                include_file.write_text("\n".join(sorted(included)) + "\n")

    success = persistence.apply_and_save(
        "user-config",
        apply,
        revert,
        confirmed=True,
    )
    return 0 if success else 1


def _delete_user():
    """Delete a user."""
    users = list_users()
    user_names = [u.pw_name for u in users]

    try:
        username = input("Username         : ").strip()
    except (EOFError, KeyboardInterrupt):
        print("\nConfiguration aborted.")
        return 1

    if not username:
        print("Error: Username cannot be empty.")
        return 1

    if username not in user_names:
        print(f"Error: User '{username}' not found.")
        return 1

    # Prevent deleting the invoking user
    invoking = get_invoking_user()
    if invoking and invoking == username:
        print("Error: Cannot delete the user currently in use.")
        return 1

    # Get home directory
    entry = pwd.getpwnam(username)
    home_path = Path(entry.pw_dir)

    # Confirm deletion of home directory
    print()
    print(f"Delete home directory ({home_path})?")
    print()
    try:
        choice = input("[y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        print("Configuration aborted.")
        return 1
    delete_home = choice == "y"

    print()
    if not confirmation.confirm():
        print("Configuration aborted.")
        return 1

    # Snapshot files
    snapshots = persistence.snapshot(PASSWD_FILE, SHADOW_FILE, GROUP_FILE)
    home_deleted = False
    home_was_included = False
    user_gid = entry.pw_gid

    def apply():
        nonlocal home_deleted, home_was_included

        # Delete user account
        executor.run("deluser", username)

        # Check if same-name group still exists and should be removed
        try:
            group = grp.getgrnam(username)
            # Only remove if no members and GID matches user's primary GID
            if group.gr_gid == user_gid and not group.gr_mem:
                executor.run("delgroup", username)
        except KeyError:
            pass

        # Handle lbu include for home
        include_file = Path("/etc/lbu/include")
        if include_file.exists():
            included = set(line.strip() for line in include_file.read_text().splitlines() if line.strip())
            home_str = str(home_path)
            if home_str in included:
                home_was_included = True
                if delete_home:
                    included.discard(home_str)
                    include_file.write_text("\n".join(sorted(included)) + "\n")

        # Delete home directory AFTER persistence commit (handled in revert logic)
        # We track it here but actual deletion happens after save
        if delete_home:
            home_deleted = True

    def revert():
        nonlocal home_deleted, home_was_included
        persistence.restore(snapshots)
        # Revert lbu include
        if home_was_included:
            include_file = Path("/etc/lbu/include")
            if include_file.exists():
                included = set(line.strip() for line in include_file.read_text().splitlines() if line.strip())
                included.add(str(home_path))
                include_file.write_text("\n".join(sorted(included)) + "\n")

    success = persistence.apply_and_save(
        "user-config",
        apply,
        revert,
        confirmed=True,
    )

    # After successful commit, delete home if requested
    if success and home_deleted:
        try:
            shutil.rmtree(home_path)
        except Exception as e:
            print(f"Warning: Could not delete '{home_path}'.")
            # Log the warning
            try:
                defaults.LOG_DIR.mkdir(parents=True, exist_ok=True)
                from datetime import datetime
                timestamp = datetime.now().strftime(defaults.LOG_TIME_FORMAT)
                log_path = defaults.LOG_DIR / f"kiyopoi-user-config-{timestamp}.log"
                with log_path.open("a") as f:
                    f.write(f"Timestamp: {datetime.now().isoformat()}\n")
                    f.write(f"Warning: Could not delete home directory '{home_path}': {e}\n")
            except OSError:
                pass

    return 0 if success else 1


def _check_config_references(username):
    """Check common config files for references to username and print warnings."""
    import re
    pattern = re.compile(rf"\b{re.escape(username)}\b")
    files_to_check = [
        Path("/etc/doas.conf"),
        Path("/etc/ssh/sshd_config"),
    ]
    # Also check /etc/doas.d/*
    doas_d = Path("/etc/doas.d")
    if doas_d.is_dir():
        files_to_check.extend(doas_d.glob("*"))

    for fpath in files_to_check:
        try:
            if fpath.is_file():
                content = fpath.read_text()
                if pattern.search(content):
                    print(f"Warning: {fpath} references '{username}'. Update it manually.")
        except OSError:
            pass


def _lbu_include_remove(path):
    """Remove a path from /etc/lbu/include."""
    include_file = Path("/etc/lbu/include")
    if not include_file.exists():
        return
    try:
        included = set(line.strip() for line in include_file.read_text().splitlines() if line.strip())
        included.discard(path)
        include_file.write_text("\n".join(sorted(included)) + "\n")
    except OSError:
        pass