from commands import hostname, timezone, user, root, network, ssh, system


def parser(args) -> int:
    """Route parsed args to the appropriate command function.

    Returns the exit code from the command function (0 on success, 1 on failure).
    """
    if args.command == "hostname":
        if args.action == "config":
            return hostname.config()
        else:
            return hostname.status()
    elif args.command == "timezone":
        if args.action == "config":
            return timezone.config()
        else:
            return timezone.status()
    elif args.command == "user":
        if args.action == "config":
            return user.config()
        elif args.action == "password":
            return user.change_password()
        else:
            return user.status()
    elif args.command == "root":
        if args.action == "password":
            return root.change_password()
        else:
            return root.status()
    elif args.command == "network":
        if args.action == "config":
            return network.config()
        elif args.action == "wifi":
            return network.switch_to_wifi()
        elif args.action == "hotspot":
            return network.switch_to_hotspot()
        else:
            return network.status()
    elif args.command == "ssh":
        if args.action == "config":
            return ssh.config()
        else:
            return ssh.status()
    elif args.command == "system":
        if args.action == "shutdown":
            return system.shutdown()
        elif args.action == "reboot":
            return system.reboot()
        else:
            return system.status()
    return 1