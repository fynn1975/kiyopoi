import getpass
import pwd
import sys
from pathlib import Path

from config import defaults
from core import confirmation
from core import executor
from core import persistence
from commands import user


# --- Status (default behavior) ---

def status():
    """Show root user information."""
    try:
        root_entry = pwd.getpwnam("root")
    except KeyError:
        print("Error: Root user not found.")
        return 1

    state = user.get_password_state("root")
    status_map = {
        "configured": "password configured",
        "none": "no password set",
        "locked": "password locked",
        "unknown": "unknown (run as root)",
    }
    status_str = status_map.get(state, "unknown")

    print(f"Username : {root_entry.pw_name}")
    print(f"UID      : {root_entry.pw_uid}")
    print(f"GID      : {root_entry.pw_gid}")
    print(f"Home     : {root_entry.pw_dir}")
    print(f"Shell    : {root_entry.pw_shell}")
    print(f"Status   : {status_str}")
    return 0


# --- Password change ---

def change_password():
    """Change root password."""
    if not executor.require_root():
        return 1

    state = user.get_password_state("root")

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
        verified = user.verify_password("root", old_password)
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
    shadow_snapshot = persistence.snapshot(user.SHADOW_FILE)

    def apply():
        ok, err = user.set_password("root", new_password)
        if not ok:
            raise RuntimeError(f"Failed to set password: {err}")

    def revert():
        persistence.restore(shadow_snapshot)

    success = persistence.apply_and_save(
        "root-password",
        apply,
        revert,
        confirmed=True,
    )
    return 0 if success else 1