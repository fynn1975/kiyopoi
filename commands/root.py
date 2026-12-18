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
    return user._change_password_interactive(target="root", log_name="root-password")