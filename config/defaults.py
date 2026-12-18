from pathlib import Path
import re

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
COMMAND_TIMEOUT = 10
LBU_TIMEOUT = 120
LOG_TIME_FORMAT = "%d-%m-%y-%H-%M"

# Network constants
WIFI_INTERFACE = "wlan0"
IWD_STATE_DIR = "/var/lib/iwd"
IWD_AP_DIR = "/var/lib/iwd/ap"
IWD_MAIN_CONF = "/etc/iwd/main.conf"
NETWORK_STATE_FILE = "/etc/kiyopoi/network.conf"
HOTSPOT_DEFAULT_SSID = "RPI-HOTSPOT"
HOTSPOT_DEFAULT_PASSPHRASE = "kiyopoi123"
HOTSPOT_DEFAULT_IP = "192.168.20.137"
HOTSPOT_DEFAULT_NETMASK = "255.255.255.0"
HOTSPOT_DEFAULT_CHANNEL = 6
WIFI_SCAN_WAIT = 4
WIFI_CONNECT_TIMEOUT = 25
HOTSPOT_START_TIMEOUT = 15

# User management constants
DEFAULT_USER_SHELL = "/bin/ash"
DEFAULT_USER_GROUPS = ("wheel", "users")
USER_HOME_PREFIXES = ("/home/", "/var/home/")
USERNAME_PATTERN = r"^[a-z_][a-z0-9_-]{0,31}$"
USERNAME_REGEX = re.compile(USERNAME_PATTERN)

# SSH constants
SSHD_CONFIG_PATH = "/etc/ssh/sshd_config"
SSHD_SERVICE = "sshd"
SSHD_BINARY_FALLBACK = "/usr/sbin/sshd"
SSHD_AUTH_KEYS = (
    ("PubkeyAuthentication", "yes"),
    ("PasswordAuthentication", "yes"),
    ("HostbasedAuthentication", "no"),
    ("PermitRootLogin", "prohibit-password"),
    ("KbdInteractiveAuthentication", "yes"),
    ("PermitEmptyPasswords", "no"),
    ("MaxAuthTries", "6"),
)
SSHD_DEFAULT_PORT = "22"
SSHD_DEFAULT_ADDRESS = "0.0.0.0"
SSHD_EXTRA_KEYS = (
    "AuthenticationMethods",
    "AllowUsers",
    "AllowGroups",
    "DenyUsers",
    "DenyGroups",
)