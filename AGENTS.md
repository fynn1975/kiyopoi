## Project: Kiyopoi Ready2Use in 10D
RPi 3 B with Alpine Linux diskless mode, **simple and ready-to-use** even if you're don't really know about
Linux with `kiyopoi` CLI Tools and just 2 physical button for shutdown and on/off hotspot. I'll reach it
just in 10 days

### Working Timeline
- Day 1: Foundation setup
- Day 2: CLI Tools
- Day 3: CLI Tools and system configuration
- Day 4: Physical control implementation
- Day 5-10: Full feature testing and documentation
> Note: Fully Hypothetic!

### Definition of Done
#### OS
Alpine Linux diskless mode running stably
#### Persistence
Configuration of `kiyopoi` that confirmed with user persists after reboot
#### System & Networking
Hostname, timezone, user, and user/root password are configurable with `kiyopoi`
WiFi and Hotspot managed by IWD
WiFi and Hotspot defined as 2 different network mode
WiFi configuration can use Automatic and Manual mode
Hotspot configuration can configured SSID and Static IP easily
#### Physical Interface
Shutdown button using safe shutdown with built-in command
Hotspot toggle can control on/off hotspot mode without conflicts WiFi mode
LED Hotspot status should on and off based on real status of hotspot
#### Other
`kiyopoi` CLI tools are writed with Python and running stably
GPIO pins are controlled with Python and responses the shutdown button and hotspot button

### CLI Design
#### Structure & Reasoning
For ease, the `kiyopoi` command will using command structure like:
kiyopoi
│
├── hostname
│   └── config
│
├── timezone
│   └── config
│
├── user
│   ├── config
│   └── password # change password
│
├── root
│   └── password
│
├── network
│   ├── status
│   ├── config
│   ├── wifi # switch mode
│   └── hotspot # switch mode
│
├── ssh
│   ├── status
│   └── config # nano /etc/ssh/sshd_config
│
└── system
    ├── status
    └── shutdown # safe shutdown
And because of the inherent nature of Alpine Linux diskless mode, I won't leave users confused
by require them to commit at every single command, but I won't leave any changes just applied without
agreement. So that's why I'll add confirmation before application, then persists the changes.
#### In-Storage Structure
kiyopoi-cli/
│
├── kiyopoi.py
│
├── core/
│   ├── __init__.py
│   ├── parser.py
│   ├── confirmation.py
│   ├── executor.py
│   └── persistence.py
│
├── commands/
│   ├── __init__.py
│   ├── hostname.py
│   ├── timezone.py
│   ├── user.py
│   ├── root.py
│   ├── network.py
│   ├── ssh.py
│   └── system.py
│
└── config/
    └── defaults.py
#### Specific Features
```sh
user.config:
    Add a user
    Rename a user
    Delete a user
network.config:
    WiFi:
        Scan and connect
        Connect to a saved network
        Add a network profile:
            Automatic settings
            Manual settings
        Modify a network profile
        Delete a network profile
```
#### Default Behaviors
Every command has a default behavior. Additional actions are explicitly invoked through
subcommands. Default behaviors are triggered by not defining the actions. It's literally
like you types in the terminal just `kiyopoi hostname`, nothing action, so the default
behaviors will be triggered. So, I've to define default behavior of any commands. I'll
define it like this:
```sh
# A. kiyopoi hostname
Current hostname : alpine-rpi
# B. kiyopoi timezone
Local time                : Wed 2026-12-16 07:10:37 WIB
Universal time            : Wed 2026-12-16 00:10:37 UTC
RTC time                  : Wed 2026-12-16 07:10:37
Time zone                 : Asia/Jakarta (WIB, +0700)
System clock synchronized : yes
NTP service               : active
RTC in local TZ           : yes
# C. kiyopoi user

Username : kiyopoi
UID      : 1000
GID      : 1000
Home     : /home/kiyopoi
Shell    : /bin/ash
Groups   : wheel, users

Username : kiyopoi_alt
UID      : 2000
GID      : 2000
Home     : /home/kiyopoi_alt
Shell    : /bin/ash
Groups   : wheel, users

## etc, any users that have /home or /var/home folder
# D. kiyopoi root
Username : root
UID      : 0
GID      : 0
Home     : /root
Shell    : /bin/ash
Status   : password configured
# E. kiyopoi network
WiFi       : Active
Interface  : wlan0
Connection : MyWiFi
IP Address : 192.168.1.137
Status     : Connected

Hotspot    : Inactive
## If its active:
Hotspot    : Active
Interface  : ap0
SSID       : RPI-HOTSPOT
IP Address : 192.168.20.137
Connected  : 2
# F. kiyopoi ssh
Service : sshd
Status  : Running
Port    : 22
Address : 0.0.0.0
Auth Settings: (
    PubkeyAuthentication=yes
    PasswordAuthentication=no
    HostbasedAuthentication=no
    PermitRootLogin=prohibit-password
    # etc abt authentication
)
# G. kiyopoi system
## its will run btop
```
#### Use Case
```sh
$ kiyopoi hostname

Current hostname : alpine-rpi
$ kiyopoi hostname config

Current hostname : alpine-rpi
New hostname     : (kiyopoi)

Apply this configuration?

[y/N]: (y)

Configuration applied.
Configuration saved.
$ kiyopoi user config

  [1] Add a user
  [2] Rename a user
  [3] Delete a user
Select an option: (1)

Username         : (user_pi)
Password         : () # keep it empty like typing sudo password
Confirm password : ()

Apply this configuration?

[y/N]: (y)

Error applying configuration!
Log: /home/pi/kiyopoi-cli/logs/kiyopoi-user-config-16-12-26-08-34.log.
Reverted.
$ kiyopoi user password

Old password     : ()
New password     : ()
Confirm password : ()

Apply this configuration?

[y/N]: (y)

Configuration applied.
Error saving configuration!
Log: /home/pi/kiyopoi-cli/logs/kiyopoi-user-password-17-12-26-14-25.log
Reverted.
```
### Physical Interface Wiring
Pin 6 RPi: Main ground connected with "-" line 1st column in breadboard
Male Pin Header: "-" line column 2-4 breadboard
#### Shutdown Button
Point G3 BB: Button Foot 1(PBS-11A)
Point B5 BB: Button Foot 2(PBS-11A)
Point F3 BB: GND Line column 3
Point A5 BB: Pin 5 RPi
#### Hotspot Button
Point G4 BB: Button Foot 1(PBS-11A)
Point B6 BB: Button Foot 2(PBS-11A)
Point F4 BB: GND Line column 2
Point A6 BB: Pin 11 RPi
#### Hotspot Status
Point E19 BB: Anode LED
Point E20 BB: Cathode LED
Point A19 BB: Pin 13 RPi
Point C20 BB: Resistor Foot 1
Resistor Foot 2: GND Line column 5
#### Interfaces Behavior
LED:
- Turns on: when hotspot is active
- Blinking: when WiFi is active and connected to any network
- Turns off: when WiFi and hotspot is inactive
Shutdown button:
- Run graceful shutdown: when clicked
Hotspot button:
- Turns on the hotspot: when clicked

## AI Agent Execution Rules
- **Target Environment:** Alpine Linux (BusyBox/ash shell, OpenRC service manager, `lbu commit` for diskless persistence, `iwd` for wireless). Do NOT use systemd (`systemctl`) or Debian-specific commands (`apt`, `useradd` without checking BusyBox `adduser` flags).
- **Code Style:** Match the existing code formatting, comments, and error-handling style in `kiyopoi.py` and existing modules.
- **Safety & Persistence:** Always follow the confirmation flow (`core/confirmation.py`) before applying system changes, and trigger persistence (`core/persistence.py`) immediately after applying changes, reverting on failure as shown in Use Cases.
- **Scope:** Only modify files explicitly requested in the prompt. Do not alter the directory structure defined in `In-Storage Structure`.
