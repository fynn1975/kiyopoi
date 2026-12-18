#!/usr/bin/env python3
import argparse
import sys

from core.parser import parser as dispatch


def main():
    parser = argparse.ArgumentParser(prog="kiyopoi", description="Kiyopoi Command Line Tool")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Subcommand: hostname
    hostname = subparsers.add_parser("hostname", help="Get or set the hostname")
    hostname_sub = hostname.add_subparsers(dest="action")
    hostname_sub.add_parser("config", help="Configure the hostname")

    # Subcommand: timezone
    timezone = subparsers.add_parser("timezone", help="Get or set the timezone")
    timezone_sub = timezone.add_subparsers(dest="action")
    timezone_sub.add_parser("config", help="Configure the timezone")

    # Subcommand: user
    user = subparsers.add_parser("user", help="Manage users")
    user_sub = user.add_subparsers(dest="action")
    user_sub.add_parser("config", help="Configure user settings")
    user_sub.add_parser("password", help="Change user password")

    # Subcommand: root
    root = subparsers.add_parser("root", help="Manage root user")
    root_sub = root.add_subparsers(dest="action")
    root_sub.add_parser("password", help="Change root password")

    # Subcommand: network
    network = subparsers.add_parser("network", help="Manage network settings")
    network_sub = network.add_subparsers(dest="action")
    network_sub.add_parser("config", help="Configure network settings")
    network_sub.add_parser("wifi", help="Switch to Wi-Fi mode")
    network_sub.add_parser("hotspot", help="Switch to Hotspot mode")

    # Subcommand: ssh
    ssh = subparsers.add_parser("ssh", help="Manage SSH settings")
    ssh_sub = ssh.add_subparsers(dest="action")
    ssh_sub.add_parser("config", help="Configure SSH settings")

    # Subcommand: system
    system = subparsers.add_parser("system", help="Monitor system status/shutdown/reboot")
    system_sub = system.add_subparsers(dest="action")
    system_sub.add_parser("shutdown", help="Shutdown the system")
    system_sub.add_parser("reboot", help="Reboot the system")

    try:
        args = parser.parse_args()
        sys.exit(dispatch(args))
    except (KeyboardInterrupt, EOFError):
        print("Aborted.")
        sys.exit(130)


if __name__ == "__main__":
    main()