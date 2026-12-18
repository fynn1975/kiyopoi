# Physical Interfaces Guide

## 1. Overview

| Component | GPIO (BCM) | Physical Pin | Function |
|-----------|------------|--------------|----------|
| Shutdown Button | GPIO3 | Pin 5 | Click = graceful shutdown |
| Hotspot Button | GPIO17 | Pin 11 | Click = toggle Hotspot ↔ WiFi |
| Status LED | GPIO27 | Pin 13 | On = Hotspot active, Blink = WiFi connected, Off = Inactive |

**LED Behavior:**
- **Solid ON** — Hotspot mode active
- **Blinking** (0.5s on/off) — WiFi mode active and connected
- **OFF** — WiFi idle/disconnected or both modes inactive

**Button Behavior:**
- **Shutdown button** — Single click initiates graceful shutdown (configurable hold time)
- **Hotspot button** — Single click toggles between Hotspot and WiFi mode

---

## 2. Files

| File | Install Location | Purpose |
|------|------------------|---------|
| `kiyopoi_gpio.py` | `/home/pi/kiyopoi-cli/` (project root) | Main GPIO handler (Python service) |
| `kiyopoi-gpio.initd` | `/etc/init.d/kiyopoi-gpio` | OpenRC service script |
| `kiyopoi-gpio.confd` | `/etc/conf.d/kiyopoi-gpio` | Configuration (pins, timeouts, root path) |
| `PHYSICAL_INTERFACES.md` | (documentation) | This guide |

---

## 3. Wiring Reference (Raspberry Pi 3 B)

```
Pin 6 (GND) ──────────────────────────────────────┐
                                                    │
Pin 5 (GPIO3) ──[Shutdown Button]──────────────────┤
                                                    ├─ Breadboard GND rail
Pin 11 (GPIO17) ──[Hotspot Button]─────────────────┤
                                                    │
Pin 13 (GPIO27) ──[Resistor]──[LED Anode]──────────┤
                                                    │
                         [LED Cathode]──────────────┘
```

- Buttons: PBS-11A or similar, connected between GPIO and GND (active-low)
- LED: Anode to GPIO27 via 220–330Ω resistor, Cathode to GND
- Internal pull-ups enabled via software (GPIO3 also has hardware pull-up)

---

## 4. Prerequisites

```sh
apk add libgpiod py3-libgpiod
```

If `apk` reports a missing package, search for the correct name:
```sh
apk search -v gpiod
# Install the Python binding it lists (e.g., py3-libgpiod or python3-libgpiod)
```

**Diskless mode note:** Configure `apk` cache so packages survive reboot:
```sh
setup-apkcache /media/mmcblk0p1/apkcache  # or your persistent partition
```
Then `lbu commit` will store the package list.

---

## 5. Installation

```sh
# 1. Copy service files
cp kiyopoi-gpio.initd /etc/init.d/kiyopoi-gpio
cp kiyopoi-gpio.confd /etc/conf.d/kiyopoi-gpio
chmod +x /etc/init.d/kiyopoi-gpio

# 2. Edit config if your CLI root is not /home/pi/kiyopoi-cli
#    vi /etc/conf.d/kiyopoi-gpio   # change KIYOPOI_ROOT

# 3. Validate configuration
python3 /home/pi/kiyopoi-cli/kiyopoi_gpio.py --root /home/pi/kiyopoi-cli --check
# Should print aligned report and exit 0

# 4. Enable and start
rc-update add kiyopoi-gpio default
rc-service kiyopoi-gpio start

# 5. Persist: include project folder in lbu, then commit
lbu include /home/pi/kiyopoi-cli
lbu commit

# 6. Reboot and verify
reboot
# After reboot: rc-service kiyopoi-gpio status
# LED should reflect current network state
```

---

## 6. Changing the CLI Root Folder (IMPORTANT)

The handler resolves the CLI root in this priority order:
1. `--root PATH` command-line flag (highest)
2. `KIYOPOI_ROOT` environment variable
3. Folder containing `kiyopoi_gpio.py` (default, no hard-coded path)

**On invalid path:** Handler prints `Error: Invalid KIYOPOI root '<path>'.` and lists missing files, then exits code 2.

### Permanent Change (survives reboot)
```sh
# 1. Edit the conf.d file
vi /etc/conf.d/kiyopoi-gpio
#    Change KIYOPOI_ROOT="/new/path/to/kiyopoi-cli"

# 2. Validate with new root
python3 /new/path/to/kiyopoi-cli/kiyopoi_gpio.py --root /new/path/to/kiyopoi-cli --check

# 3. Restart service
rc-service kiyopoi-gpio restart

# 4. Update lbu include list and commit
lbu include /new/path/to/kiyopoi-cli
lbu commit
```
Note: The init script launches the handler from `${KIYOPOI_ROOT}`, so the Python file must exist there.

### One-off Manual Run
```sh
# Via flag
python3 /home/pi/kiyopoi-cli/kiyopoi_gpio.py --root /tmp/test-cli --check

# Via environment (temporary)
KIYOPOI_ROOT=/tmp/test-cli python3 /home/pi/kiyopoi-cli/kiyopoi_gpio.py --check
```

### Moving the Entire Project Folder
```sh
# 1. Move folder
mv /home/pi/kiyopoi-cli /opt/kiyopoi-cli

# 2. Update conf.d
vi /etc/conf.d/kiyopoi-gpio
#    KIYOPOI_ROOT="/opt/kiyopoi-cli"

# 3. Update lbu includes
lbu include /opt/kiyopoi-cli
#    (remove old: edit /etc/lbu/include manually if needed)

# 4. Validate and restart
python3 /opt/kiyopoi-cli/kiyopoi_gpio.py --root /opt/kiyopoi-cli --check
rc-service kiyopoi-gpio restart
lbu commit
```

---

## 7. Testing Without Hardware

### Configuration Check (`--check`)
```sh
python3 kiyopoi_gpio.py --check
# Prints aligned report, validates root, config, GPIO lib, chip, network state
# Exit 0 = OK, 2 = error (with details)
```

### Simulation Mode (`--simulate`)
```sh
python3 kiyopoi_gpio.py --simulate
# No real GPIO. Interactive commands:
#   s  = simulate shutdown click (shows dry-run commands)
#   h  = simulate hotspot toggle (shows dry-run network switch)
#   q  = quit
# Actions are NEVER executed (no poweroff, no CLI calls).
```

---

## 8. Changing Pins and Timings

Edit `/etc/conf.d/kiyopoi-gpio` and restart:

| Variable | Default | Description |
|----------|---------|-------------|
| `KIYOPOI_SHUTDOWN_GPIO` | 3 | BCM GPIO for shutdown button |
| `KIYOPOI_HOTSPOT_GPIO` | 17 | BCM GPIO for hotspot button |
| `KIYOPOI_LED_GPIO` | 27 | BCM GPIO for status LED |
| `KIYOPOI_DEBOUNCE_MS` | 50 | Debounce time (ms) |
| `KIYOPOI_SHUTDOWN_HOLD_SECONDS` | 0 | Hold time for shutdown (0 = click) |
| `KIYOPOI_LED_BLINK_INTERVAL` | 0.5 | Blink half-cycle (seconds) |
| `KIYOPOI_STATUS_POLL_SECONDS` | 3 | Idle network poll interval |
| `KIYOPOI_ACTION_TIMEOUT_SECONDS` | 60 | CLI network switch timeout |

**Constraints:** All three GPIOs must be distinct (0–53). Timings must be positive.

```sh
rc-service kiyopoi-gpio restart
lbu commit
```

---

## 9. Service Management and Logs

| Command | Action |
|---------|--------|
| `rc-service kiyopoi-gpio start` | Start service |
| `rc-service kiyopoi-gpio stop` | Stop service (sends SIGTERM, LED turns off) |
| `rc-service kiyopoi-gpio restart` | Restart |
| `rc-service kiyopoi-gpio status` | Show status |

**Log Locations:**
- Service output: `/var/log/kiyopoi-gpio.log` (stdout/stderr from daemon)
- Handler error logs: `<KIYOPOI_ROOT>/logs/kiyopoi-gpio-<action>-DD-MM-YY-HH-MM.log`
  - Created on failed network switches or shutdown fallback
  - Contains: timestamp, command, stdin sent, exit code, stdout, stderr, state before/after

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| Button no response | Wrong GPIO, no pull-up, wiring | Check `--check` output, verify wiring, try `KIYOPOI_DEBOUNCE_MS=100` |
| LED never lights | Wrong GPIO, LED polarity, missing resistor | Verify anode to GPIO27, cathode via resistor to GND |
| LED wrong state | State detection mismatch | Run `kiyopoi network` and compare; check `get_state()` logic |
| Service won't start | `--check` fails | Read error output; common: missing `py3-libgpiod`, wrong `KIYOPOI_ROOT` |
| `gpio-shutdown` conflict | Kernel handles pin 5 | **Do not enable** `dtoverlay=gpio-shutdown` in `config.txt` — this handler owns GPIO3 |
| Permission/library error | Not root or missing libgpiod | Run as root (OpenRC does); `apk add libgpiod py3-libgpiod` |
| Wrong chip selected | Multiple gpiochips | Set `KIYOPOI_GPIO_CHIP=/dev/gpiochipX` in conf.d |

---

## 11. Uninstall

```sh
rc-service kiyopoi-gpio stop
rc-update del kiyopoi-gpio default
rm /etc/init.d/kiyopoi-gpio /etc/conf.d/kiyopoi-gpio
# Remove from lbu include if added:
# edit /etc/lbu/include to remove /home/pi/kiyopoi-cli
lbu commit
```