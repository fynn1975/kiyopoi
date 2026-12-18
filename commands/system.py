import os
import shutil
import subprocess
import sys

from config import defaults
from core import confirmation
from core import executor
from core import persistence


def _has_tty():
    """Check if stdin and stdout are connected to a TTY."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _power(command):
    """Run power command (poweroff or reboot) after sync and persistence save."""
    # Persist all configuration changes before shutdown/reboot
    try:
        persistence.save()
    except Exception as e:
        print(f"Error saving configuration: {e}")
        log_path = executor.write_log(f"system-{command}", e)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        return False

    try:
        subprocess.run(["sync"], check=True)
        result = subprocess.run([command], check=False)
        return result.returncode == 0
    except (FileNotFoundError, subprocess.CalledProcessError) as e:
        print(f"Error during {command}: {e}")
        return False


def power_off():
    """Power off the system (non-interactive, for GPIO daemon)."""
    return _power("poweroff")


def power_reboot():
    """Reboot the system (non-interactive, for GPIO daemon)."""
    return _power("reboot")


def status():
    """Show system status (runs btop or top)."""
    if not _has_tty():
        print("Error: This command requires an interactive terminal.")
        return 1

    if shutil.which("btop"):
        try:
            subprocess.run(["btop"], check=False)
        except KeyboardInterrupt:
            pass
        return 0

    print("btop is not installed, using top.")
    print("Install it with: apk add btop")
    try:
        subprocess.run(["top"], check=False)
    except KeyboardInterrupt:
        pass
    return 0


def shutdown():
    """Shutdown the system."""
    if not executor.require_root():
        return 1

    # Check for uncommitted changes
    pending = persistence.pending_changes()
    if pending:
        print("Warning: Unsaved changes will be lost:")
        for line in pending[:10]:
            print(f"  {line}")
        if len(pending) > 10:
            print(f"  ... ({len(pending) - 10} more)")

    # Custom confirmation
    if not confirmation.confirm("Shutdown the system now?"):
        print("Shutdown aborted.")
        return 0

    print("Shutting down...")
    if not _power("poweroff"):
        print("Error: Failed to shutdown the system.")
        # Write error log
        error = RuntimeError("poweroff command failed")
        log_path = executor.write_log("system-shutdown", error)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        return 1
    return 0


def reboot():
    """Reboot the system."""
    if not executor.require_root():
        return 1

    # Check for uncommitted changes
    pending = persistence.pending_changes()
    if pending:
        print("Warning: Unsaved changes will be lost:")
        for line in pending[:10]:
            print(f"  {line}")
        if len(pending) > 10:
            print(f"  ... ({len(pending) - 10} more)")

    # Custom confirmation
    if not confirmation.confirm("Reboot the system now?"):
        print("Reboot aborted.")
        return 0

    print("Rebooting...")
    if not _power("reboot"):
        print("Error: Failed to reboot the system.")
        # Write error log
        error = RuntimeError("reboot command failed")
        log_path = executor.write_log("system-reboot", error)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        return 1
    return 0