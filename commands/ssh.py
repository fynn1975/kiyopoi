import difflib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from config import defaults
from core import confirmation
from core import executor
from core import persistence


def _run(*command, timeout=3):
    """Run a command and return (returncode, output).

    Returns (None, \"\") on FileNotFoundError or TimeoutExpired.
    """
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None, ""
    output = result.stdout.strip() + ("\\n" + result.stderr.strip() if result.stderr else "")
    output = output.strip()
    return result.returncode, output


def _sshd_binary():
    """Return path to sshd binary, or None if not found."""
    binary = shutil.which("sshd")
    if binary:
        return binary
    fallback = Path(defaults.SSHD_BINARY_FALLBACK)
    if fallback.exists():
        return str(fallback)
    return None


def _service_state():
    """Return service state string from rc-service."""
    retcode, _ = _run("rc-service", defaults.SSHD_SERVICE, "status")
    if retcode is None:
        return "Unknown"
    if retcode == 0:
        return "Running"
    if retcode == 3:
        return "Stopped"
    if retcode == 32:
        return "Crashed"
    return "Unknown"


MAX_INCLUDE_DEPTH = 3

def _parse_sshd_config(path, depth=0):
    """Parse sshd_config file with OpenSSH semantics.

    Returns dict with lowercase keys. Multi-value keys (Port, ListenAddress)
    return list of values. First occurrence wins for other keys.
    Stops at Match line. Supports Include with max depth MAX_INCLUDE_DEPTH.
    """
    config = {}
    ports = []
    listen_addresses = []

    def _process_file(filepath, current_depth):
        nonlocal config, ports, listen_addresses
        if current_depth > MAX_INCLUDE_DEPTH:
            return
        try:
            content = filepath.read_text()
        except OSError:
            return

        lines = content.splitlines()
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue

            # Stop at Match block
            if stripped.lower().startswith("match "):
                break

            # Handle Include
            if stripped.lower().startswith("include "):
                parts = stripped.split(None, 1)
                if len(parts) == 2:
                    glob_pattern = parts[1].strip()
                    # Remove surrounding quotes
                    if glob_pattern.startswith('"') and glob_pattern.endswith('"'):
                        glob_pattern = glob_pattern[1:-1]
                    elif glob_pattern.startswith("'") and glob_pattern.endswith("'"):
                        glob_pattern = glob_pattern[1:-1]

                    # Resolve relative to /etc/ssh
                    if not Path(glob_pattern).is_absolute():
                        glob_path = Path("/etc/ssh") / glob_pattern
                    else:
                        glob_path = Path(glob_pattern)

                    matches = sorted(glob_path.parent.glob(glob_path.name))
                    for match in matches:
                        if match.is_file():
                            _process_file(match, current_depth + 1)
                continue

            # Parse Key Value or Key=Value
            if "=" in stripped:
                key, value = stripped.split("=", 1)
            else:
                parts = stripped.split(None, 1)
                if len(parts) != 2:
                    continue
                key, value = parts

            key_lower = key.lower()
            value = value.strip()

            # Strip surrounding double quotes
            if value.startswith('"') and value.endswith('"') and len(value) >= 2:
                value = value[1:-1]

            # Lowercase yes/no values
            if value.lower() in ("yes", "no"):
                value = value.lower()

            if key_lower == "port":
                if value not in ports:
                    ports.append(value)
            elif key_lower == "listenaddress":
                if value not in listen_addresses:
                    listen_addresses.append(value)
            elif key_lower not in config:
                config[key_lower] = value

    _process_file(Path(path), depth)

    if ports:
        config["port"] = ports
    if listen_addresses:
        config["listenaddress"] = listen_addresses

    return config


def _listen_hosts(values):
    """Extract host part from ListenAddress values."""
    hosts = []
    for value in values:
        # Handle [::1]:22 -> ::1
        if value.startswith("[") and "]" in value:
            bracket_end = value.index("]")
            host = value[1:bracket_end]
        else:
            # Handle IPv6 without brackets or host:port
            # Find last colon (for port)
            if ":" in value and value.count(":") == 1:
                # Could be IPv4:port or host:port
                host = value.split(":")[0]
            elif value.count(":") > 1:
                # Likely IPv6 without brackets
                if value.endswith(":22") or value.endswith(":443") or value.endswith(":80"):
                    host = value.rsplit(":", 1)[0]
                else:
                    host = value
            else:
                host = value

        if host not in hosts:
            hosts.append(host)
    return hosts


def status():
    """Show SSH status."""
    sshd_binary = _sshd_binary()
    if sshd_binary is None:
        print("Service : sshd")
        print("Status  : Not installed")
        return 0

    state = _service_state()

    # Parse sshd_config
    config = _parse_sshd_config(defaults.SSHD_CONFIG_PATH)

    # Port
    ports = config.get("port", [])
    if not ports:
        ports = [defaults.SSHD_DEFAULT_PORT]
    port_str = ", ".join(ports)

    # Address
    listen_addresses = config.get("listenaddress", [])
    if not listen_addresses:
        addresses = [defaults.SSHD_DEFAULT_ADDRESS]
    else:
        addresses = _listen_hosts(listen_addresses)
    address_str = ", ".join(addresses)

    print(f"Service : sshd")
    print(f"Status  : {state}")
    print(f"Port    : {port_str}")
    print(f"Address : {address_str}")
    print("Auth Settings: (")

    for key, default in defaults.SSHD_AUTH_KEYS:
        value = config.get(key.lower(), default)
        print(f"    {key}={value}")

    print(")")

    # Extra keys (only if set)
    for key in defaults.SSHD_EXTRA_KEYS:
        value = config.get(key.lower())
        if value:
            if isinstance(value, list):
                print(f"{key}={ ' '.join(value)}")
            else:
                print(f"{key}={value}")

    return 0


def _check_editor_available():
    """Check if nano or vi is available, return editor name."""
    if shutil.which("nano"):
        return "nano"
    if shutil.which("vi"):
        return "vi"
    return None


def config():
    """Configure SSH settings by editing sshd_config."""
    # Pre-check 1: sshd installed
    sshd_binary = _sshd_binary()
    if sshd_binary is None:
        print("Error: OpenSSH server is not installed.")
        print("Install it with: apk add openssh")
        return 1

    # Pre-check 2: root privileges
    if not executor.require_root():
        return 1

    # Pre-check 3: config file exists
    config_path = Path(defaults.SSHD_CONFIG_PATH)
    if not config_path.exists():
        print(f"Error: {defaults.SSHD_CONFIG_PATH} not found.")
        return 1

    # Pre-check 4: interactive terminal
    if not sys.stdin.isatty():
        print("Error: This command requires an interactive terminal.")
        return 1

    # Read original file as bytes and remember stat
    original_bytes = config_path.read_bytes()
    original_stat = config_path.stat()
    was_running = (_service_state() == "Running")

    # Create temp copy
    temp_path = None
    fd, temp_path_str = tempfile.mkstemp(prefix="kiyopoi-sshd_config-", dir="/tmp")
    os.close(fd)
    temp_path = Path(temp_path_str)
    temp_path.write_bytes(original_bytes)
    temp_path.chmod(0o600)

    try:
        # Pick editor
        editor = _check_editor_available()
        if editor is None:
            print("Error: Neither nano nor vi is available.")
            return 1
        if editor == "vi":
            print("nano is not installed, using vi.")

        # Run editor
        try:
            subprocess.run([editor, str(temp_path)], check=False)
        except Exception as e:
            print(f"Error running editor: {e}")
            return 1

        # Read edited file
        edited_bytes = temp_path.read_bytes()

        # Check if changed
        if edited_bytes == original_bytes:
            print("No changes made.")
            return 0

        # Validate with sshd -t
        try:
            result = subprocess.run(
                [sshd_binary, "-t", "-f", str(temp_path)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except FileNotFoundError:
            print("Error: sshd binary not found for validation.")
            return 1
        except subprocess.TimeoutExpired:
            print("Error: sshd validation timed out.")
            return 1

        if result.returncode != 0:
            stderr = result.stderr.strip()
            if "no hostkeys available" in stderr.lower():
                print("Warning: Host keys do not exist yet, configuration cannot be fully validated.")
            else:
                print("Error: Invalid sshd configuration.")
                lines = stderr.splitlines()
                for line in lines[:10]:
                    print(f"  {line}")
                if len(lines) > 10:
                    print(f"  ... ({len(lines) - 10} more lines)")
                print("Configuration aborted.")
                return 1

        # Show changes
        original_lines = original_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
        edited_lines = edited_bytes.decode("utf-8", errors="replace").splitlines(keepends=True)
        diff = list(difflib.unified_diff(original_lines, edited_lines, n=3))
        # Filter only + and - lines (skip +++ and --- headers)
        changes = []
        for line in diff:
            if line.startswith("+++") or line.startswith("---"):
                continue
            if line.startswith("+") or line.startswith("-"):
                changes.append(line.rstrip("\\n"))

        if changes:
            print()
            print(f"Changes in {defaults.SSHD_CONFIG_PATH}:")
            print()
            for line in changes[:20]:
                print(f"  {line}")
            if len(changes) > 20:
                print(f"  ... ({len(changes) - 20} more lines)")

        # Security validation: check critical settings
        edited_config = _parse_sshd_config(str(temp_path))
        
        # Lockout warning: check PasswordAuthentication and PubkeyAuthentication
        pw_auth = edited_config.get("passwordauthentication", "yes").lower()
        pk_auth = edited_config.get("pubkeyauthentication", "yes").lower()
        if pw_auth == "no" and pk_auth == "no":
            print("Warning: Both password and public key authentication are disabled. You may be locked out of SSH.")
        
        # PermitRootLogin validation
        permit_root = edited_config.get("permitrootlogin", "prohibit-password").lower()
        if permit_root == "yes":
            print("Warning: PermitRootLogin=yes allows root password login. Consider 'prohibit-password' or 'no'.")
        elif permit_root == "no":
            print("Info: PermitRootLogin=no - root login disabled.")
        
        # X11Forwarding validation
        x11_fwd = edited_config.get("x11forwarding", "no").lower()
        if x11_fwd == "yes":
            print("Warning: X11Forwarding=yes enabled. Consider disabling if not needed.")
        
        # PermitEmptyPasswords validation
        empty_pw = edited_config.get("permitemptypasswords", "no").lower()
        if empty_pw == "yes":
            print("Warning: PermitEmptyPasswords=yes allows empty passwords. Security risk!")

        # Confirmation
        if not confirmation.confirm():
            print("Configuration aborted.")
            return 0

        # Apply with rollback using persistence.apply_and_save
        def apply():
            # Atomic write
            tmp_path = Path(defaults.SSHD_CONFIG_PATH + ".kiyopoi.tmp")
            tmp_path.write_bytes(edited_bytes)
            os.chmod(tmp_path, original_stat.st_mode)
            os.chown(tmp_path, original_stat.st_uid, original_stat.st_gid)
            os.replace(tmp_path, config_path)

            # Restart sshd if it was running
            if was_running:
                retcode, output = _run("rc-service", defaults.SSHD_SERVICE, "restart", timeout=15)
                if retcode != 0:
                    raise RuntimeError(f"Failed to restart sshd: {output}")
                # Verify it's running
                if _service_state() != "Running":
                    raise RuntimeError("sshd failed to start after restart")

        def revert():
            # Restore original bytes
            tmp_path = Path(defaults.SSHD_CONFIG_PATH + ".kiyopoi.tmp")
            tmp_path.write_bytes(original_bytes)
            os.chmod(tmp_path, original_stat.st_mode)
            os.chown(tmp_path, original_stat.st_uid, original_stat.st_gid)
            os.replace(tmp_path, config_path)

            # Restart sshd if it was running
            if was_running:
                retcode, output = _run("rc-service", defaults.SSHD_SERVICE, "restart", timeout=15)
                if retcode != 0:
                    # Best effort - log but don't raise
                    pass

        success = persistence.apply_and_save(
            "ssh-config",
            apply,
            revert,
            confirmed=True,
        )
        return 0 if success else 1

    finally:
        # Always clean up temp file
        temp_path.unlink(missing_ok=True)