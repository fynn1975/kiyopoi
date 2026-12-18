import configparser
import getpass
import ipaddress
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from config import defaults
from core import confirmation
from core import executor
from core import persistence


def _run(*command, timeout=defaults.COMMAND_TIMEOUT):
    """Run a command and return stdout, or None on failure."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _strip_ansi(text):
    """Remove ANSI escape sequences from text."""
    if text is None:
        return None
    return re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text)


def _check_iwd_available():
    """Check if iwd tools are available."""
    if shutil.which("iwctl") is None:
        print("Error: Required tool 'iwctl' not found.")
        print("Install it with: apk add iwd iw")
        return False
    if shutil.which("iw") is None:
        print("Error: Required tool 'iw' not found.")
        print("Install it with: apk add iwd iw")
        return False
    return True


def _check_root():
    """Check if running as root."""
    if os.geteuid() != 0:
        print("Error: This command must be run as root.")
        return False
    return True


def _ensure_iwd_main_conf():
    """Ensure /etc/iwd/main.conf has EnableNetworkConfiguration=true."""
    conf_path = Path(defaults.IWD_MAIN_CONF)
    conf_path.parent.mkdir(parents=True, exist_ok=True)

    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str

    if conf_path.exists():
        parser.read(conf_path)

    changed = False
    if "General" not in parser:
        parser["General"] = {}
        changed = True
    if parser["General"].get("EnableNetworkConfiguration") != "true":
        parser["General"]["EnableNetworkConfiguration"] = "true"
        changed = True

    if changed:
        # Atomic write
        with tempfile.NamedTemporaryFile(mode="w", dir=conf_path.parent, delete=False) as tmp:
            parser.write(tmp)
            tmp_path = Path(tmp.name)
        try:
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, conf_path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        # Restart IWD
        _run("rc-service", "iwd", "restart")
        # Wait for iwctl to work again
        for _ in range(10):
            time.sleep(1)
            if _run("iwctl", "device", "list") is not None:
                break

    # Ensure iwd is in default runlevel
    if _run("rc-update", "show", "default") is not None:
        if "iwd" not in _run("rc-update", "show", "default"):
            _run("rc-update", "add", "iwd", "default")

    # Warn about /etc/network/interfaces conflict
    interfaces_path = Path("/etc/network/interfaces")
    if interfaces_path.exists():
        content = interfaces_path.read_text()
        if defaults.WIFI_INTERFACE in content:
            print(f"Warning: {defaults.WIFI_INTERFACE} is defined in /etc/network/interfaces and may conflict with IWD.")


def _rfkill_unblock():
    """Unblock wifi via rfkill if available."""
    if shutil.which("rfkill"):
        _run("rfkill", "unblock", "wifi")


def _wifi_interface():
    """Get the wifi interface name."""
    out = _run("iwctl", "device", "list")
    if out is None:
        return None
    out = _strip_ansi(out)
    for line in out.splitlines():
        if defaults.WIFI_INTERFACE in line and ("wlan" in line or "phy" in line):
            parts = line.split()
            if parts:
                return parts[0]
    # Auto-detect first device
    for line in out.splitlines():
        if line.strip() and not line.startswith("---") and not line.startswith("Name"):
            parts = re.split(r"\s{2,}", line.strip())
            if parts and not parts[0].startswith(">"):
                return parts[0]
    return None


def _current_mode(iface):
    """Get current mode of the interface (station or ap)."""
    out = _run("iwctl", "device", iface, "show")
    if out is None:
        return None
    out = _strip_ansi(out)
    for line in out.splitlines():
        stripped = line.strip()
        # iwctl output may have '*' prefix for settable properties
        parts = stripped.split(None, 2)
        if len(parts) >= 2 and parts[1] == "Mode":
            if len(parts) > 2:
                return parts[2].strip().lower()
            return "station"
        if stripped.startswith("Mode"):
            # Fallback for formats without '*' prefix
            parts = stripped.split(None, 1)
            if len(parts) > 1:
                return parts[1].strip().lower()
    return None


def _station_info(iface):
    """Get station connection info."""
    out = _run("iwctl", "station", iface, "show")
    if out is None:
        return {"state": None, "connected_network": None}
    out = _strip_ansi(out)
    state = None
    connected_network = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("State"):
            # iwctl uses space-separated columns, not colons
            parts = stripped.split(None, 1)
            if len(parts) > 1:
                state = parts[1].strip().lower()
        elif stripped.startswith("Connected network"):
            # iwctl uses space-separated columns, not colons
            parts = stripped.split(None, 2)
            if len(parts) > 2:
                connected_network = parts[2].strip()
    return {"state": state, "connected_network": connected_network}


def _ipv4_address(iface):
    """Get IPv4 address of an interface."""
    out = _run("ip", "-4", "-o", "addr", "show", "dev", iface)
    if out is None:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "inet":
            return parts[3].split("/")[0]
    return None


def _ap_info(iface):
    """Get AP (hotspot) info."""
    out = _run("iwctl", "ap", iface, "show")
    if out is None:
        return {"started": False, "ssid": None}
    out = _strip_ansi(out)
    started = False
    ssid = None
    for line in out.splitlines():
        stripped = line.strip()
        if stripped.startswith("Started"):
            # iwctl uses space-separated columns, not colons
            parts = stripped.split(None, 1)
            if len(parts) > 1:
                started = parts[1].strip().lower() == "true"
        elif stripped.startswith("Name"):
            # iwctl uses space-separated columns, not colons
            parts = stripped.split(None, 1)
            if len(parts) > 1:
                ssid = parts[1].strip()
    return {"started": started, "ssid": ssid}


def _connected_clients(iface):
    """Get number of connected clients to hotspot."""
    out = _run("iw", "dev", iface, "station", "dump")
    if out is None:
        return "unknown"
    count = 0
    for line in out.splitlines():
        if line.strip().startswith("Station"):
            count += 1
    return str(count)


def _get_saved_networks():
    """Get list of saved WiFi networks from IWD."""
    out = _run("iwctl", "known-networks", "list")
    if out is None:
        return []
    out = _strip_ansi(out)
    networks = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("---") or line.startswith("Name"):
            continue
        parts = re.split(r"\s{2,}", line)
        if parts and not parts[0].startswith(">"):
            networks.append({"name": parts[0], "security": parts[1] if len(parts) > 1 else "unknown"})
    return networks


def _scan_networks(iface):
    """Scan for available WiFi networks."""
    _rfkill_unblock()
    _run("iwctl", "station", iface, "scan")
    time.sleep(defaults.WIFI_SCAN_WAIT)
    out = _run("iwctl", "station", iface, "get-networks")
    if out is None:
        return []
    out = _strip_ansi(out)
    networks = []
    for line in out.splitlines():
        line = line.strip()
        if not line or line.startswith("---") or line.startswith("Network name") or line.startswith("SSID"):
            continue
        parts = re.split(r"\s{2,}", line)
        if len(parts) >= 3 and not parts[0].startswith(">"):
            networks.append({
                "ssid": parts[0],
                "security": parts[1] if len(parts) > 1 else "open",
                "signal": parts[2] if len(parts) > 2 else "?",
            })
    # Sort by signal strength (descending)
    networks.sort(key=lambda x: x["signal"] if x["signal"] != "?" else "-100", reverse=True)
    return networks


def _profile_filename(ssid, ext):
    """Generate IWD profile filename for given SSID and extension."""
    if re.match(r"^[A-Za-z0-9 _-]+$", ssid):
        return f"{ssid}.{ext}"
    else:
        hex_ssid = ssid.encode("utf-8").hex().lower()
        return f"={hex_ssid}.{ext}"


def _ssid_from_filename(filename):
    """Extract SSID from IWD profile filename."""
    name = Path(filename).stem
    if name.startswith("="):
        try:
            return bytes.fromhex(name[1:]).decode("utf-8")
        except Exception:
            return name[1:]
    return name


def _load_profile(filepath):
    """Load IWD profile file preserving all keys."""
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str
    if filepath.exists():
        parser.read(filepath)
    return parser


def _write_profile_atomic(filepath, parser):
    """Write IWD profile atomically with 0600 permissions."""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=filepath.parent, delete=False) as tmp:
        parser.write(tmp)
        tmp_path = Path(tmp.name)
    try:
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, filepath)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _parse_ipv4_netmask(value):
    """Parse netmask from dotted or CIDR format, return dotted."""
    value = value.strip()
    # Handle CIDR notation: 24, /24, or dotted
    if value.startswith("/"):
        value = value[1:]
    if value.isdigit():
        # CIDR prefix length
        try:
            prefix = int(value)
            if 0 <= prefix <= 32:
                net = ipaddress.IPv4Network(f"0.0.0.0/{prefix}", strict=False)
                return str(net.netmask)
        except Exception:
            return None
    # Dotted notation
    try:
        ipaddress.IPv4Address(value)
        return value
    except Exception:
        return None


def _validate_ssid(ssid):
    """Validate SSID: 1-32 UTF-8 bytes, no control chars."""
    if not ssid:
        return False, "SSID cannot be empty."
    if len(ssid.encode("utf-8")) > 32:
        return False, "SSID must be 32 bytes or less (UTF-8)."
    if any(ord(c) < 32 for c in ssid):
        return False, "SSID cannot contain control characters."
    return True, ""


def _validate_passphrase(passphrase):
    """Validate passphrase: 8-63 printable ASCII."""
    if not passphrase:
        return False, "Passphrase cannot be empty."
    if len(passphrase) < 8 or len(passphrase) > 63:
        return False, "Passphrase must be 8-63 characters."
    if not all(32 <= ord(c) <= 126 for c in passphrase):
        return False, "Passphrase must contain only printable ASCII characters."
    return True, ""


def _validate_ipv4(ip_str):
    """Validate IPv4 address."""
    try:
        ipaddress.IPv4Address(ip_str)
        return True, ""
    except Exception:
        return False, "Invalid IPv4 address."


def _validate_gateway_in_subnet(gateway, ip, netmask):
    """Check if gateway is in the subnet defined by ip/netmask."""
    try:
        net = ipaddress.IPv4Network(f"{ip}/{netmask}", strict=False)
        return ipaddress.IPv4Address(gateway) in net
    except Exception:
        return False


def _validate_dns(dns_str):
    """Validate DNS servers (1-3 IPv4 addresses)."""
    if not dns_str:
        return False, "DNS cannot be empty."
    parts = re.split(r"[\s,]+", dns_str.strip())
    if len(parts) < 1 or len(parts) > 3:
        return False, "Must provide 1-3 DNS servers."
    for dns in parts:
        try:
            ipaddress.IPv4Address(dns)
        except Exception:
            return False, f"Invalid DNS address: {dns}"
    return True, ""


def _validate_hotspot_ip(ip_str):
    """Validate hotspot IP is a usable host address in a private range."""
    try:
        ip = ipaddress.IPv4Address(ip_str)
        # Check private ranges
        if not (ip.is_private):
            return False, "Hotspot IP must be in a private range (RFC1918)."
        # Not network or broadcast - check common subnets
        # We can't know the netmask here, but at least ensure it's not .0 or .255 in last octet for /24
        parts = ip_str.split(".")
        if len(parts) == 4:
            last = int(parts[3])
            if last == 0 or last == 255:
                return False, "Hotspot IP cannot be network or broadcast address."
        return True, ""
    except Exception:
        return False, "Invalid IPv4 address."


def _get_network_state():
    """Read saved network mode from state file."""
    try:
        content = Path(defaults.NETWORK_STATE_FILE).read_text().strip()
        if content.startswith("mode="):
            return content.split("=", 1)[1]
    except Exception:
        pass
    return None


def _set_network_state(mode):
    """Write network mode to state file."""
    Path(defaults.NETWORK_STATE_FILE).parent.mkdir(parents=True, exist_ok=True)
    Path(defaults.NETWORK_STATE_FILE).write_text(f"mode={mode}\n")


def _ensure_ap_dir():
    """Ensure AP directory exists."""
    Path(defaults.IWD_AP_DIR).mkdir(parents=True, exist_ok=True)


def get_state():
    """Return {'mode': 'wifi'|'hotspot'|'none', 'wifi_connected': bool, 'hotspot_active': bool}."""
    # Silent check - don't print errors for GPIO/LED use
    if shutil.which("iwctl") is None or shutil.which("iw") is None:
        return {"mode": "none", "wifi_connected": False, "hotspot_active": False}

    iface = _wifi_interface()
    if iface is None:
        return {"mode": "none", "wifi_connected": False, "hotspot_active": False}

    mode = _current_mode(iface)
    station = _station_info(iface)
    ap = _ap_info(iface)

    wifi_connected = station["state"] == "connected"
    hotspot_active = ap["started"]

    current_mode = "none"
    if hotspot_active:
        current_mode = "hotspot"
    elif wifi_connected or station["state"] == "connecting":
        current_mode = "wifi"

    return {
        "mode": current_mode,
        "wifi_connected": wifi_connected,
        "hotspot_active": hotspot_active,
    }


def _format_status_line(label, value, max_label_len):
    """Format a status line with aligned colon."""
    return f"{label.ljust(max_label_len)} : {value}"


def _print_aligned_block(lines):
    """Print lines with colons aligned."""
    max_label_len = max(len(label) for label, _ in lines)
    for label, value in lines:
        print(_format_status_line(label, value, max_label_len))


def status():
    """Show network status."""
    if not _check_iwd_available():
        return 1

    _ensure_iwd_main_conf()

    iface = _wifi_interface()
    if iface is None:
        print("Error: No wireless interface found.")
        return 1

    mode = _current_mode(iface)
    station = _station_info(iface)
    ap = _ap_info(iface)

    # Build WiFi block
    wifi_lines = []
    if mode == "station" or (mode is None and station["state"] is not None):
        wifi_lines.append(("WiFi", "Active"))
        wifi_lines.append(("Interface", iface))
        if station["connected_network"]:
            wifi_lines.append(("Connection", station["connected_network"]))
        else:
            wifi_lines.append(("Connection", "-"))
        ip = _ipv4_address(iface)
        wifi_lines.append(("IP Address", ip if ip else "-"))
        if station["state"] == "connected":
            wifi_lines.append(("Status", "Connected"))
        elif station["state"] == "connecting":
            wifi_lines.append(("Status", "Connecting"))
        else:
            wifi_lines.append(("Status", "Disconnected"))
    else:
        wifi_lines.append(("WiFi", "Inactive"))

    # Build Hotspot block
    hotspot_lines = []
    if mode == "ap" and ap["started"]:
        hotspot_lines.append(("Hotspot", "Active"))
        hotspot_lines.append(("Interface", iface))
        hotspot_lines.append(("SSID", ap["ssid"] if ap["ssid"] else "-"))
        ip = _ipv4_address(iface)
        hotspot_lines.append(("IP Address", ip if ip else "-"))
        clients = _connected_clients(iface)
        hotspot_lines.append(("Connected", clients))
    else:
        hotspot_lines.append(("Hotspot", "Inactive"))

    # Print with aligned colons per block
    if wifi_lines:
        _print_aligned_block(wifi_lines)
    print()
    if hotspot_lines:
        _print_aligned_block(hotspot_lines)

    return 0


def _disconnect_wifi(iface):
    """Disconnect from current WiFi network."""
    _run("iwctl", "station", iface, "disconnect")


def _stop_hotspot(iface):
    """Stop hotspot AP."""
    _run("iwctl", "ap", iface, "stop")


def _switch_to_station(iface):
    """Switch interface to station mode."""
    _run("iwctl", "device", iface, "set-property", "Mode", "station")


def _switch_to_ap(iface):
    """Switch interface to AP mode."""
    _run("iwctl", "device", iface, "set-property", "Mode", "ap")


def _wait_for_mode(iface, expected_mode, timeout):
    """Wait for interface to reach expected mode."""
    start = time.time()
    while time.time() - start < timeout:
        current = _current_mode(iface)
        if current == expected_mode:
            return True
        time.sleep(1)
    return False


def _wait_for_wifi_connected(iface, timeout):
    """Wait for WiFi to connect."""
    start = time.time()
    while time.time() - start < timeout:
        station = _station_info(iface)
        if station["state"] == "connected":
            return True
        time.sleep(1)
    return False


def _wait_for_hotspot_started(iface, timeout):
    """Wait for hotspot to start and get IP."""
    start = time.time()
    while time.time() - start < timeout:
        ap = _ap_info(iface)
        if ap["started"]:
            ip = _ipv4_address(iface)
            if ip:
                return True
        time.sleep(1)
    return False


def _create_default_hotspot_profile():
    """Create default hotspot profile if it doesn't exist."""
    _ensure_ap_dir()
    profile_path = Path(defaults.IWD_AP_DIR) / _profile_filename(defaults.HOTSPOT_DEFAULT_SSID, "ap")
    if not profile_path.exists():
        parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
        parser.optionxform = str
        parser["General"] = {"Channel": str(defaults.HOTSPOT_DEFAULT_CHANNEL)}
        parser["Security"] = {"Passphrase": defaults.HOTSPOT_DEFAULT_PASSPHRASE}
        parser["IPv4"] = {
            "Address": defaults.HOTSPOT_DEFAULT_IP,
            "Netmask": defaults.HOTSPOT_DEFAULT_NETMASK,
            "Gateway": defaults.HOTSPOT_DEFAULT_IP,
        }
        _write_profile_atomic(profile_path, parser)
        return True
    return False


def _apply_hotspot_profile(iface, ssid):
    """Start hotspot with given profile."""
    _run("iwctl", "ap", iface, "start-profile", ssid)


def _get_saved_hotspot_profiles():
    """Get list of saved hotspot profiles."""
    ap_dir = Path(defaults.IWD_AP_DIR)
    if not ap_dir.exists():
        return []
    profiles = []
    for f in ap_dir.glob("*.ap"):
        ssid = _ssid_from_filename(f.name)
        profiles.append({"ssid": ssid, "file": f})
    return profiles


def _load_hotspot_profile(ssid):
    """Load hotspot profile by SSID."""
    profile_path = Path(defaults.IWD_AP_DIR) / _profile_filename(ssid, "ap")
    return _load_profile(profile_path)


def _save_hotspot_profile(ssid, passphrase, channel=None, ip=None, netmask=None):
    """Save hotspot profile."""
    _ensure_ap_dir()
    profile_path = Path(defaults.IWD_AP_DIR) / _profile_filename(ssid, "ap")
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str
    if profile_path.exists():
        parser.read(profile_path)

    if "General" not in parser:
        parser["General"] = {}
    if channel is None:
        channel = parser["General"].get("Channel", str(defaults.HOTSPOT_DEFAULT_CHANNEL))
    parser["General"]["Channel"] = str(channel)

    if "Security" not in parser:
        parser["Security"] = {}
    parser["Security"]["Passphrase"] = passphrase

    if "IPv4" not in parser:
        parser["IPv4"] = {}
    if ip is None:
        ip = parser["IPv4"].get("Address", defaults.HOTSPOT_DEFAULT_IP)
    parser["IPv4"]["Address"] = ip
    if netmask is None:
        netmask = parser["IPv4"].get("Netmask", defaults.HOTSPOT_DEFAULT_NETMASK)
    parser["IPv4"]["Netmask"] = netmask
    parser["IPv4"]["Gateway"] = ip

    _write_profile_atomic(profile_path, parser)


def _delete_hotspot_profile(ssid):
    """Delete hotspot profile."""
    profile_path = Path(defaults.IWD_AP_DIR) / _profile_filename(ssid, "ap")
    if profile_path.exists():
        profile_path.unlink()


def _connect_wifi(iface, ssid):
    """Connect to a WiFi network."""
    _rfkill_unblock()
    return _run("iwctl", "station", iface, "connect", ssid)


def _forget_wifi(ssid):
    """Forget a WiFi network."""
    return _run("iwctl", "known-networks", ssid, "forget")


def _load_wifi_profile(ssid):
    """Load WiFi profile by SSID (check both .psk and .open)."""
    state_dir = Path(defaults.IWD_STATE_DIR)
    for ext in ("psk", "open"):
        profile_path = state_dir / _profile_filename(ssid, ext)
        if profile_path.exists():
            return _load_profile(profile_path), ext
    return None, None


def _save_wifi_profile(ssid, passphrase, hidden=False, ipv4_config=None):
    """Save WiFi profile. ipv4_config is dict with keys: address, netmask, gateway, dns (list) or None for DHCP."""
    state_dir = Path(defaults.IWD_STATE_DIR)
    state_dir.mkdir(parents=True, exist_ok=True)

    if passphrase:
        ext = "psk"
    else:
        ext = "open"

    profile_path = state_dir / _profile_filename(ssid, ext)
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str

    # Load existing if any to preserve unknown keys
    if profile_path.exists():
        parser.read(profile_path)

    if passphrase:
        if "Security" not in parser:
            parser["Security"] = {}
        parser["Security"]["Passphrase"] = passphrase
        # Remove stale PreSharedKey if passphrase changed
        if "PreSharedKey" in parser.get("Security", {}):
            del parser["Security"]["PreSharedKey"]
    else:
        # Open network - remove Security section if present
        if "Security" in parser:
            del parser["Security"]

    if "Settings" not in parser:
        parser["Settings"] = {}
    parser["Settings"]["AutoConnect"] = "true"
    if hidden:
        parser["Settings"]["Hidden"] = "true"
    elif "Hidden" in parser["Settings"]:
        del parser["Settings"]["Hidden"]

    if ipv4_config:
        if "IPv4" not in parser:
            parser["IPv4"] = {}
        parser["IPv4"]["Address"] = ipv4_config["address"]
        parser["IPv4"]["Netmask"] = ipv4_config["netmask"]
        parser["IPv4"]["Gateway"] = ipv4_config["gateway"]
        parser["IPv4"]["DNS"] = " ".join(ipv4_config["dns"])
    else:
        # DHCP - remove IPv4 section
        if "IPv4" in parser:
            del parser["IPv4"]

    _write_profile_atomic(profile_path, parser)


def _delete_wifi_profile(ssid):
    """Delete WiFi profile."""
    state_dir = Path(defaults.IWD_STATE_DIR)
    for ext in ("psk", "open"):
        profile_path = state_dir / _profile_filename(ssid, ext)
        if profile_path.exists():
            profile_path.unlink()


def _get_all_wifi_profiles():
    """Get all saved WiFi profiles."""
    state_dir = Path(defaults.IWD_STATE_DIR)
    if not state_dir.exists():
        return []
    profiles = []
    for f in state_dir.glob("*.psk"):
        profiles.append({"ssid": _ssid_from_filename(f.name), "security": "psk"})
    for f in state_dir.glob("*.open"):
        profiles.append({"ssid": _ssid_from_filename(f.name), "security": "open"})
    return profiles


def config():
    """Configure network settings (WiFi or Hotspot)."""
    if not _check_root():
        return 1
    if not _check_iwd_available():
        return 1

    _ensure_iwd_main_conf()

    iface = _wifi_interface()
    if iface is None:
        print("Error: No wireless interface found.")
        return 1

    print("  [1] WiFi")
    print("  [2] Hotspot")
    try:
        choice = input("Select an option: (1) ").strip() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    if choice == "1":
        return _config_wifi(iface)
    elif choice == "2":
        return _config_hotspot(iface)
    else:
        print("Error: Invalid option.")
        return 1


def _config_wifi(iface):
    """WiFi configuration submenu."""
    print()
    print("  [1] Scan and connect")
    print("  [2] Connect to a saved network")
    print("  [3] Add a network profile")
    print("  [4] Modify a network profile")
    print("  [5] Delete a network profile")
    try:
        choice = input("Select an option: (1) ").strip() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    if choice == "1":
        return _wifi_scan_and_connect(iface)
    elif choice == "2":
        return _wifi_connect_saved(iface)
    elif choice == "3":
        return _wifi_add_profile(iface)
    elif choice == "4":
        return _wifi_modify_profile(iface)
    elif choice == "5":
        return _wifi_delete_profile(iface)
    else:
        print("Error: Invalid option.")
        return 1


def _wifi_scan_and_connect(iface):
    """Scan and connect to a network."""
    networks = _scan_networks(iface)
    if not networks:
        print("No networks found.")
        return 1

    print()
    for i, net in enumerate(networks, 1):
        print(f"  [{i}] {net['ssid']} ({net['security']}, {net['signal']})")

    try:
        choice = int(input("Select network: ").strip())
        if choice < 1 or choice > len(networks):
            print("Error: Invalid selection.")
            return 1
    except (ValueError, EOFError, KeyboardInterrupt):
        print()
        return 1

    selected = networks[choice - 1]
    ssid = selected["ssid"]
    security = selected["security"]

    if security.lower() != "open":
        try:
            passphrase = getpass.getpass("Password: ").strip()
            confirm = getpass.getpass("Confirm password: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
        if passphrase != confirm:
            print("Error: Passwords do not match.")
            return 1
        valid, msg = _validate_passphrase(passphrase)
        if not valid:
            print(f"Error: {msg}")
            return 1
    else:
        passphrase = ""

    # Save profile
    _save_wifi_profile(ssid, passphrase)

    print()
    print(f"Network: {ssid}")
    print(f"Mode: Automatic (DHCP)")
    if not confirmation.confirm():
        _delete_wifi_profile(ssid)
        return 1

    # Connect
    _rfkill_unblock()
    result = _connect_wifi(iface, ssid)

    # Wait for connection
    if _wait_for_wifi_connected(iface, defaults.WIFI_CONNECT_TIMEOUT):
        _set_network_state("wifi")
        persistence.ensure_network_paths_included()
        print("Configuration applied.")
        try:
            persistence.save()
        except Exception as e:
            # Rollback: remove profile
            _delete_wifi_profile(ssid)
            print("Error saving configuration!")
            log_path = executor.write_log("network-config", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            return 1
        print("Configuration saved.")
        return 0
    else:
        # Rollback: remove profile
        _delete_wifi_profile(ssid)
        print("Error applying configuration!")
        log_path = executor.write_log("network-config", Exception("WiFi connection timeout"))
        print(f"Log: {log_path if log_path else 'unavailable'}")
        print("Reverted.")
        return 1


def _wifi_connect_saved(iface):
    """Connect to a saved network."""
    profiles = _get_all_wifi_profiles()
    if not profiles:
        print("No saved networks.")
        return 1

    print()
    for i, prof in enumerate(profiles, 1):
        print(f"  [{i}] {prof['ssid']} ({prof['security']})")

    try:
        choice = int(input("Select network: ").strip())
        if choice < 1 or choice > len(profiles):
            print("Error: Invalid selection.")
            return 1
    except (ValueError, EOFError, KeyboardInterrupt):
        print()
        return 1

    selected = profiles[choice - 1]
    ssid = selected["ssid"]

    # Ensure we're in station mode
    if _current_mode(iface) != "station":
        _switch_to_station(iface)
        _wait_for_mode(iface, "station", 5)

    _rfkill_unblock()
    _connect_wifi(iface, ssid)

    if _wait_for_wifi_connected(iface, defaults.WIFI_CONNECT_TIMEOUT):
        _set_network_state("wifi")
        persistence.ensure_network_paths_included()
        print("Configuration applied.")
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("network-config", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            return 1
        print("Configuration saved.")
        return 0
    else:
        print("Error: Connection timed out.")
        return 1


def _wifi_add_profile(iface):
    """Add a new WiFi network profile."""
    try:
        ssid = input("SSID: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    valid, msg = _validate_ssid(ssid)
    if not valid:
        print(f"Error: {msg}")
        return 1

    # Check if already exists
    profiles = _get_all_wifi_profiles()
    if any(p["ssid"] == ssid for p in profiles):
        print("Error: Network profile already exists.")
        return 1

    print("  [1] Automatic (DHCP)")
    print("  [2] Manual (static IP)")
    try:
        mode_choice = input("Select mode: (1) ").strip() or "1"
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    try:
        passphrase = getpass.getpass("Password (empty for open network): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    if passphrase:
        try:
            confirm = getpass.getpass("Confirm password: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
        if passphrase != confirm:
            print("Error: Passwords do not match.")
            return 1
        valid, msg = _validate_passphrase(passphrase)
        if not valid:
            print(f"Error: {msg}")
            return 1

    hidden = False
    ipv4_config = None

    if mode_choice == "2":
        # Manual mode
        try:
            hidden_input = input("Hidden network? [y/N]: ").strip().lower()
            hidden = hidden_input == "y"
        except (EOFError, KeyboardInterrupt):
            print()
            return 1

        try:
            ip = input("IP Address: ").strip()
            netmask = input("Netmask (e.g., 255.255.255.0 or 24): ").strip()
            gateway = input("Gateway: ").strip()
            dns = input("DNS (space or comma separated, 1-3): ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1

        valid, msg = _validate_ipv4(ip)
        if not valid:
            print(f"Error: {msg}")
            return 1

        netmask = _parse_ipv4_netmask(netmask)
        if netmask is None:
            print("Error: Invalid netmask.")
            return 1

        valid, msg = _validate_ipv4(gateway)
        if not valid:
            print(f"Error: {msg}")
            return 1

        if not _validate_gateway_in_subnet(gateway, ip, netmask):
            print("Error: Gateway must be in the same subnet.")
            return 1

        valid, msg = _validate_dns(dns)
        if not valid:
            print(f"Error: {msg}")
            return 1

        dns_list = re.split(r"[\s,]+", dns.strip())
        ipv4_config = {
            "address": ip,
            "netmask": netmask,
            "gateway": gateway,
            "dns": dns_list,
        }

    print()
    print(f"SSID: {ssid}")
    print(f"Mode: {'Manual (static IP)' if mode_choice == '2' else 'Automatic (DHCP)'}")
    if passphrase:
        print("Security: WPA2/3")
    else:
        print("Security: Open")
    if ipv4_config:
        print(f"IP: {ipv4_config['address']}/{ipv4_config['netmask']}")
        print(f"Gateway: {ipv4_config['gateway']}")
        print(f"DNS: {', '.join(ipv4_config['dns'])}")

    if not confirmation.confirm():
        return 1

    _save_wifi_profile(ssid, passphrase, hidden=hidden, ipv4_config=ipv4_config)
    persistence.ensure_network_paths_included()
    print("Configuration applied.")
    try:
        persistence.save()
    except Exception as e:
        print("Error saving configuration!")
        log_path = executor.write_log("network-config", e)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        print("Reverted.")
        return 1
    print("Configuration saved.")
    return 0


def _wifi_modify_profile(iface):
    """Modify an existing WiFi network profile."""
    profiles = _get_all_wifi_profiles()
    if not profiles:
        print("No saved networks.")
        return 1

    print()
    for i, prof in enumerate(profiles, 1):
        print(f"  [{i}] {prof['ssid']} ({prof['security']})")

    try:
        choice = int(input("Select network: ").strip())
        if choice < 1 or choice > len(profiles):
            print("Error: Invalid selection.")
            return 1
    except (ValueError, EOFError, KeyboardInterrupt):
        print()
        return 1

    selected = profiles[choice - 1]
    ssid = selected["ssid"]

    # Load current profile
    parser, ext = _load_wifi_profile(ssid)
    if parser is None:
        print("Error: Profile not found.")
        return 1

    current_passphrase = parser.get("Security", {}).get("Passphrase", "")
    current_hidden = parser.get("Settings", {}).get("Hidden", "false").lower() == "true"
    current_ipv4 = None
    if "IPv4" in parser:
        current_ipv4 = {
            "address": parser["IPv4"].get("Address", ""),
            "netmask": parser["IPv4"].get("Netmask", ""),
            "gateway": parser["IPv4"].get("Gateway", ""),
            "dns": parser["IPv4"].get("DNS", "").split(),
        }

    print()
    try:
        passphrase = getpass.getpass(f"Password (empty to keep current): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    if passphrase:
        try:
            confirm = getpass.getpass("Confirm password: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 1
        if passphrase != confirm:
            print("Error: Passwords do not match.")
            return 1
        valid, msg = _validate_passphrase(passphrase)
        if not valid:
            print(f"Error: {msg}")
            return 1
    else:
        passphrase = current_passphrase

    print("  [1] Automatic (DHCP)")
    print("  [2] Manual (static IP)")
    current_mode = "2" if current_ipv4 else "1"
    try:
        mode_choice = input(f"Select mode: ({current_mode}) ").strip() or current_mode
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    hidden = current_hidden
    ipv4_config = None

    if mode_choice == "2":
        try:
            hidden_input = input(f"Hidden network? [y/N]: ({'y' if current_hidden else 'n'}) ").strip().lower()
            hidden = hidden_input == "y"
        except (EOFError, KeyboardInterrupt):
            print()
            return 1

        try:
            ip = input(f"IP Address: ({current_ipv4['address'] if current_ipv4 else ''}) ").strip() or (current_ipv4["address"] if current_ipv4 else "")
            netmask = input(f"Netmask: ({current_ipv4['netmask'] if current_ipv4 else '255.255.255.0'}) ").strip() or (current_ipv4["netmask"] if current_ipv4 else "255.255.255.0")
            gateway = input(f"Gateway: ({current_ipv4['gateway'] if current_ipv4 else ''}) ").strip() or (current_ipv4["gateway"] if current_ipv4 else "")
            dns = input(f"DNS: ({' '.join(current_ipv4['dns']) if current_ipv4 else '1.1.1.1 8.8.8.8'}) ").strip() or (" ".join(current_ipv4["dns"]) if current_ipv4 else "1.1.1.1 8.8.8.8")
        except (EOFError, KeyboardInterrupt):
            print()
            return 1

        valid, msg = _validate_ipv4(ip)
        if not valid:
            print(f"Error: {msg}")
            return 1

        netmask = _parse_ipv4_netmask(netmask)
        if netmask is None:
            print("Error: Invalid netmask.")
            return 1

        valid, msg = _validate_ipv4(gateway)
        if not valid:
            print(f"Error: {msg}")
            return 1

        if not _validate_gateway_in_subnet(gateway, ip, netmask):
            print("Error: Gateway must be in the same subnet.")
            return 1

        valid, msg = _validate_dns(dns)
        if not valid:
            print(f"Error: {msg}")
            return 1

        dns_list = re.split(r"[\s,]+", dns.strip())
        ipv4_config = {
            "address": ip,
            "netmask": netmask,
            "gateway": gateway,
            "dns": dns_list,
        }

    print()
    print(f"SSID: {ssid}")
    print(f"Mode: {'Manual (static IP)' if mode_choice == '2' else 'Automatic (DHCP)'}")
    if passphrase:
        print("Security: WPA2/3")
    else:
        print("Security: Open")
    if ipv4_config:
        print(f"IP: {ipv4_config['address']}/{ipv4_config['netmask']}")
        print(f"Gateway: {ipv4_config['gateway']}")
        print(f"DNS: {', '.join(ipv4_config['dns'])}")

    if not confirmation.confirm():
        return 1

    # Save profile
    _save_wifi_profile(ssid, passphrase, hidden=hidden, ipv4_config=ipv4_config)

    # If currently connected to this network, reconnect
    station = _station_info(iface)
    if station["connected_network"] == ssid:
        _connect_wifi(iface, ssid)
        _wait_for_wifi_connected(iface, defaults.WIFI_CONNECT_TIMEOUT)

    persistence.ensure_network_paths_included()
    print("Configuration applied.")
    try:
        persistence.save()
    except Exception as e:
        print("Error saving configuration!")
        log_path = executor.write_log("network-config", e)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        print("Reverted.")
        return 1
    print("Configuration saved.")
    return 0


def _wifi_delete_profile(iface):
    """Delete a WiFi network profile."""
    profiles = _get_all_wifi_profiles()
    if not profiles:
        print("No saved networks.")
        return 1

    print()
    for i, prof in enumerate(profiles, 1):
        print(f"  [{i}] {prof['ssid']} ({prof['security']})")

    try:
        choice = int(input("Select network: ").strip())
        if choice < 1 or choice > len(profiles):
            print("Error: Invalid selection.")
            return 1
    except (ValueError, EOFError, KeyboardInterrupt):
        print()
        return 1

    selected = profiles[choice - 1]
    ssid = selected["ssid"]

    # Check if currently connected
    station = _station_info(iface)
    was_connected = station["connected_network"] == ssid

    try:
        confirm = input(f"Delete '{ssid}'? [y/N]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return 1
    if confirm != "y":
        print("Configuration aborted.")
        return 1

    if was_connected:
        _disconnect_wifi(iface)

    # Try iwctl forget first
    _forget_wifi(ssid)
    # Also remove files directly
    _delete_wifi_profile(ssid)

    persistence.ensure_network_paths_included()
    print("Configuration applied.")
    try:
        persistence.save()
    except Exception as e:
        print("Error saving configuration!")
        log_path = executor.write_log("network-config", e)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        print("Reverted.")
        return 1
    print("Configuration saved.")
    return 0


def _config_hotspot(iface):
    """Configure hotspot settings."""
    profiles = _get_saved_hotspot_profiles()
    current_ssid = defaults.HOTSPOT_DEFAULT_SSID
    current_passphrase = defaults.HOTSPOT_DEFAULT_PASSPHRASE
    current_ip = defaults.HOTSPOT_DEFAULT_IP
    current_netmask = defaults.HOTSPOT_DEFAULT_NETMASK
    current_channel = defaults.HOTSPOT_DEFAULT_CHANNEL

    if profiles:
        # Use first profile as current
        parser = _load_hotspot_profile(profiles[0]["ssid"])
        current_ssid = profiles[0]["ssid"]
        current_passphrase = parser.get("Security", {}).get("Passphrase", defaults.HOTSPOT_DEFAULT_PASSPHRASE)
        current_ip = parser.get("IPv4", {}).get("Address", defaults.HOTSPOT_DEFAULT_IP)
        current_netmask = parser.get("IPv4", {}).get("Netmask", defaults.HOTSPOT_DEFAULT_NETMASK)
        current_channel = parser.get("General", {}).get("Channel", str(defaults.HOTSPOT_DEFAULT_CHANNEL))
    else:
        print("Hotspot profile not found. Using defaults. Run 'kiyopoi network config' to change.")

    print()
    try:
        ssid = input(f"SSID: ({current_ssid}) ").strip() or current_ssid
        passphrase = getpass.getpass(f"Password: ({current_passphrase}) ").strip() or current_passphrase
        confirm = getpass.getpass(f"Confirm password: ({current_passphrase}) ").strip() or current_passphrase
        ip = input(f"Static IP: ({current_ip}) ").strip() or current_ip
        netmask = input(f"Netmask: ({current_netmask}) ").strip() or current_netmask
    except (EOFError, KeyboardInterrupt):
        print()
        return 1

    if passphrase != confirm:
        print("Error: Passwords do not match.")
        return 1

    valid, msg = _validate_ssid(ssid)
    if not valid:
        print(f"Error: {msg}")
        return 1

    valid, msg = _validate_passphrase(passphrase)
    if not valid:
        print(f"Error: {msg}")
        return 1

    valid, msg = _validate_hotspot_ip(ip)
    if not valid:
        print(f"Error: {msg}")
        return 1

    netmask = _parse_ipv4_netmask(netmask)
    if netmask is None:
        print("Error: Invalid netmask.")
        return 1

    if not _validate_gateway_in_subnet(ip, ip, netmask):
        print("Error: IP must be in the subnet defined by netmask.")
        return 1

    print()
    print(f"SSID: {ssid}")
    print(f"Static IP: {ip}/{netmask}")

    if not confirmation.confirm():
        return 1

    # Save hotspot profile
    _save_hotspot_profile(ssid, passphrase, channel=current_channel, ip=ip, netmask=netmask)

    # If hotspot is currently active with different SSID, we'll apply on next switch
    persistence.ensure_network_paths_included()
    print("Configuration applied.")
    try:
        persistence.save()
    except Exception as e:
        print("Error saving configuration!")
        log_path = executor.write_log("network-config", e)
        print(f"Log: {log_path if log_path else 'unavailable'}")
        print("Reverted.")
        return 1
    print("Configuration saved.")
    return 0


def switch_to_wifi():
    """Switch to WiFi mode."""
    if not _check_root():
        return 1
    if not _check_iwd_available():
        return 1

    _ensure_iwd_main_conf()

    iface = _wifi_interface()
    if iface is None:
        print("Error: No wireless interface found.")
        return 1

    current_mode = _current_mode(iface)
    if current_mode == "station":
        station = _station_info(iface)
        if station["state"] == "connected":
            print("Already in WiFi mode.")
            return 0
        # Station mode but not connected - still try to connect

    # Snapshot for rollback
    prev_mode = current_mode
    prev_ssid = None
    if prev_mode == "ap":
        ap = _ap_info(iface)
        prev_ssid = ap["ssid"]

    # Stop hotspot if active
    if prev_mode == "ap":
        _stop_hotspot(iface)

    # Switch to station mode
    _switch_to_station(iface)
    if not _wait_for_mode(iface, "station", 10):
        print("Error: Failed to switch to station mode.")
        return 1

    # Try to connect to a saved network
    profiles = _get_all_wifi_profiles()
    connected = False
    if profiles:
        # Try to connect to the first saved network (or last connected)
        for prof in profiles:
            _rfkill_unblock()
            _connect_wifi(iface, prof["ssid"])
            if _wait_for_wifi_connected(iface, defaults.WIFI_CONNECT_TIMEOUT):
                connected = True
                break

    if not connected and profiles:
        print("Note: No saved WiFi network. Use 'kiyopoi network config' to add one.")
        # Mode switch succeeded but no connection
        _set_network_state("wifi")
        persistence.ensure_network_paths_included()
        print("Configuration applied.")
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("network-wifi", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            return 1
        print("Configuration saved.")
        return 0

    if connected:
        _set_network_state("wifi")
        persistence.ensure_network_paths_included()
        print("Configuration applied.")
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("network-wifi", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            return 1
        print("Configuration saved.")
        return 0
    else:
        # No profiles at all
        print("Note: No saved WiFi network. Use 'kiyopoi network config' to add one.")
        _set_network_state("wifi")
        persistence.ensure_network_paths_included()
        print("Configuration applied.")
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("network-wifi", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            return 1
        print("Configuration saved.")
        return 0


def switch_to_hotspot():
    """Switch to Hotspot mode."""
    if not _check_root():
        return 1
    if not _check_iwd_available():
        return 1

    _ensure_iwd_main_conf()

    iface = _wifi_interface()
    if iface is None:
        print("Error: No wireless interface found.")
        return 1

    current_mode = _current_mode(iface)
    if current_mode == "ap":
        ap = _ap_info(iface)
        if ap["started"]:
            print("Already in Hotspot mode.")
            return 0

    # Snapshot for rollback
    prev_mode = current_mode
    prev_ssid = None
    if prev_mode == "station":
        station = _station_info(iface)
        prev_ssid = station["connected_network"]

    # Disconnect WiFi if connected
    if prev_mode == "station":
        _disconnect_wifi(iface)

    # Ensure default hotspot profile exists
    _create_default_hotspot_profile()

    # Get current hotspot profile
    profiles = _get_saved_hotspot_profiles()
    if not profiles:
        print("Error: No hotspot profile found.")
        return 1
    ssid = profiles[0]["ssid"]

    # Switch to AP mode
    _switch_to_ap(iface)
    if not _wait_for_mode(iface, "ap", 10):
        print("Error: Failed to switch to AP mode.")
        # Try to revert
        if prev_mode == "station":
            _switch_to_station(iface)
            _wait_for_mode(iface, "station", 10)
            if prev_ssid:
                _rfkill_unblock()
                _connect_wifi(iface, prev_ssid)
        return 1

    # Start hotspot
    _apply_hotspot_profile(iface, ssid)

    if _wait_for_hotspot_started(iface, defaults.HOTSPOT_START_TIMEOUT):
        _set_network_state("hotspot")
        persistence.ensure_network_paths_included()
        print("Configuration applied.")
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("network-hotspot", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            return 1
        print("Configuration saved.")
        return 0
    else:
        print("Error: Failed to start hotspot.")
        # Revert
        _stop_hotspot(iface)
        if prev_mode == "station":
            _switch_to_station(iface)
            _wait_for_mode(iface, "station", 10)
            if prev_ssid:
                _rfkill_unblock()
                _connect_wifi(iface, prev_ssid)
        return 1