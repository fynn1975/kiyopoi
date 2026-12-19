import os
import socket
import re
import subprocess
from pathlib import Path

from core import confirmation
from core import executor
from core import persistence

from config import defaults

hostname_file_path = Path("/etc/hostname")

def status() -> int:
    try:
        with open(hostname_file_path, "r") as f:
            current_hostname = f.read().strip()
        # AGENTS.md spec: "Current hostname : alpine-rpi" (space before colon)
        print(f"Current hostname : {current_hostname}")
        return 0
    except Exception as e:
        print(f"Error reading hostname: {e}")
        return 1

RESERVED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "broadcasthost",
    "",  # empty
}

def _validate_hostname(hostname):
    # Hostname must be 1-63 characters long, can contain letters, digits, and hyphens
    # It cannot start or end with a hyphen
    if len(hostname) < 1 or len(hostname) > 63:
        return False
    if not re.match(r'^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?$', hostname):
        return False
    # Check reserved names (case-insensitive)
    if hostname.lower() in RESERVED_HOSTNAMES:
        return False
    return True

def config() -> int:
    if os.geteuid() != 0:
        print("Error: This command must be run as root.")
        return 1

    current_hostname = socket.gethostname()
    print(f"Current hostname : {current_hostname}")
    new_hostname = input("New hostname: ").strip()

    if not _validate_hostname(new_hostname):
        print("Error: Invalid hostname.")
        print("Hostname must be 1-63 characters long, can contain letters, digits, and hyphens, and cannot start or end with a hyphen.")
        return 1

    if new_hostname == current_hostname:
        print("Error: Hostname is already configured.")
        return 1

    print(f"\nCurrent hostname : {current_hostname}")
    print(f"New hostname : {new_hostname}")
    if not confirmation.confirm():
        print("Configuration aborted.")
        return 1

    try:
        # Write the new hostname to /etc/hostname
        old_hostname = hostname_file_path.read_text().strip()
        with open(hostname_file_path, "w") as f:
            f.write(new_hostname + "\n")

        # Apply the new hostname immediately
        try:
            subprocess.run(["hostname", new_hostname], check=True)
            print("Configuration applied.")
        except subprocess.CalledProcessError:
            print("Error applying configuration.")
            hostname_file_path.write_text(old_hostname + "\n")  # Revert to old hostname
            print("Reverted.")
            return 1

        # Persist configuration
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("hostname-config", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            hostname_file_path.write_text(old_hostname + "\n")
            subprocess.run(["hostname", old_hostname], check=False)
            return 1
        print("Configuration saved.")
        return 0

    except Exception as e:
        print(f"Error applying configuration: {e}")
        return 1