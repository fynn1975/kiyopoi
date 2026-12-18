import socket
import re
import subprocess
from pathlib import Path

hostname_file_path = Path("/etc/hostname")

def status():
    try:
        with open(hostname_file_path, "r") as f:
            current_hostname = f.read().strip()
        print(f"Current hostname: {current_hostname}")
    except Exception as e:
        print(f"Error reading hostname: {e}")

def _validate_hostname(hostname):
    # Hostname must be 1-63 characters long, can contain letters, digits, and hyphens
    # It cannot start or end with a hyphen
    if len(hostname) < 1 or len(hostname) > 63:
        return False
    if not re.match(r'^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?$', hostname):
        return False
    return True

def config():
    current_hostname = socket.gethostname()
    print(f"Current hostname: {current_hostname}")
    new_hostname = input("New hostname: ").strip()

    if not _validate_hostname(new_hostname):
        print("Error: Invalid hostname. ")
        print("Hostname must be 1-63 characters long, can contain letters, digits, and hyphens, and cannot start or end with a hyphen.")
        return

    if new_hostname == current_hostname:
        print("Error: Hostname is already configured.")
        return

    print(f"\nCurrent hostname: {current_hostname}")
    print(f"New hostname: {new_hostname}")
    answer = input("Apply this configuration? (y/n): ").strip().lower()
    if answer != "y":
        print("Configuration aborted.")
        return

    try:
        # Write the new hostname to /etc/hostname
        old_hostname = hostname_file_path.read_text().strip()
        with open(hostname_file_path, "w") as f:
            f.write(new_hostname + "\n")

        # Apply the new hostname immediately
        try:
            subprocess.run(["hostname", new_hostname], check=True)
            print(f"Configuration applied.")
        except subprocess.CalledProcessError:
            print("Error applying configuration. ")
            hostname_file_path.write_text(old_hostname + "\n")  # Revert to old hostname
            print("Reverted.")
            return

    except Exception as e:
        print(f"Error applying configuration: {e}")
        return