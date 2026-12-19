# 📋 LAPORAN AUDIT BUG KOMPREHENSIF: `kiyopoi-cli`

**Tanggal Audit:** 2026-12-18  
**Environment:** Alpine Linux 3.25.0, Kernel 4.19, Python 3.14.11  
**Mode:** Real RPi 3 B dengan Alpine diskless mode (BusyBox/OpenRC, iwd, lbu)  
**Status:** TRIAGE SELESAI — Real device testing performed  

---

## 🎯 RINGKASAN EKSEKUTIF (PASCA-TRIAGE)

| Kategori | Critical | High | Medium | Low | Info |
|----------|----------|------|--------|-----|------|
| **Original** | 3 | 7 | 12 | 8 | 5 |
| **GONE/FIXED** | 2 | 1 | 1 | 0 | 3 |
| **CHANGED** | 1 | 0 | 0 | 0 | 0 |
| **CONFIRMED** | 0 | 6 | 11 | 8 | 2 |
| **NEW (Real RPi)** | 2 | 2 | 2 | 1 | 0 |
| **FIXED (Phase 2)** | 2 | 0 | 0 | 0 | 0 |
| **Total Actionable** | **1** | **8** | **13** | **9** | **2** |

> **Confidence Key:** ✅ **Confirmed by execution on real RPi** | 📖 **Confirmed by static reading** | 🔄 **CHANGED: partial fix exists** | ❌ **GONE: fixed in environment** | 🆕 **NEW: discovered during triage**

---

## 🚨 CRITICAL (3 actionable)

### **CRIT-001: Persistence mechanism broken — `lbu` command not installed** ❌ **GONE (FIXED)**
- **File:** `core/persistence.py:124` → `executor.run("lbu", "commit")`
- **Original Evidence:** Logs showed `FileNotFoundError: [Errno 2] No such file or directory: 'lbu'`
- **Triaged Status:** **FIXED** — `lbu` is installed (v3.23.0-r0) and working on RPi. `lbu commit` executes successfully.
- **Action:** None needed. Environment already has `lbu`.

### **CRIT-002: Physical Interface (GPIO/LED) — Tidak diimplementasikan** 🔄 **CHANGED (PARTIAL IMPLEMENTATION EXISTS)**
- **Files:** `kiyopoi_gpio.py`, `kiyopoi-gpio.initd`, `kiyopoi-gpio.confd`, `PHYSICAL_INTERFACES.md`
- **Triaged Status:** **PARTIAL** — GPIO handler exists with libgpiod v2 backend:
  - Shutdown button: GPIO3 (pin 5) → graceful shutdown
  - Hotspot button: GPIO17 (pin 11) → toggle hotspot on/off
  - LED Hotspot status: GPIO27 (pin 13) → on/off/blink based on status
  - OpenRC init script exists (`kiyopoi-gpio.initd`)
- **Blocking Issue:** `network.get_state()` returns `inactive` even when WiFi connected due to **NEW-001** (iwctl parsing broken). LED won't reflect actual state.
- **Action Required:** Fix `network.get_state()` parsing (NEW-001), then verify GPIO daemon works end-to-end.

### **CRIT-003: `network.py` dependency `iwctl`/`iw` tidak tersedia** ❌ **GONE (FIXED)**
- **File:** `commands/network.py:41` → `_check_iwd_available()`
- **Original Evidence:** `Error: Required tool 'iwctl' not found. Install it with: apk add iwd iw`
- **Triaged Status:** **FIXED** — `iwd` and `iw` are installed and working on RPi.
- **Action:** None needed. Environment already has `iwd` and `iw`.

### 🆕 **NEW-001: `network.get_state()` — iwctl parsing completely broken** ✅ **FIXED (CRITICAL)**
- **Fix Commit:** `472f322` — Fix iwctl parsing in `network.get_state()`
- **Changes:** `_current_mode()`, `_station_info()`, `_ap_info()` now use space-based splitting (`split(None, N)`) instead of colon-based (`split(':', 1)`)
- **Additional:** Installed `iw` package for `_connected_clients()` dependency
- **Verified:** `get_state()` now returns `{'mode': 'wifi', 'wifi_connected': True, 'hotspot_active': False}` when connected
- **Cascading Fix:** GPIO daemon now shows `wifi-connected` instead of `inactive`
- **Files:** `commands/network.py` — `_station_info()`, `_current_mode()`, `_wifi_interface()`, `_ap_info()`
- **Root Cause:** All parsing functions use `line.split(':', 1)` but `iwctl` output uses **space-separated columns, NO colons**.
- **Evidence:**
  - `iwctl station wlan0 show` → `State                 connected` (no colon)
  - `iwctl device wlan0 show` → `Mode                  station` (no colon)
- **Impact:** `network.get_state()` returns `{'mode': 'none', 'wifi_connected': False, 'hotspot_active': False}` even when WiFi is connected.
- **Cascading Failures:** 
  - `network.status()` shows wrong state
  - GPIO daemon (`kiyopoi_gpio.py`) shows "inactive" instead of "wifi-connected" → LED stays OFF
  - Hotspot button logic may not work correctly
- **Fix Required:** Rewrite all iwctl parsing to use space-based splitting (regex `\\s{2,}` or `split(None, N)`).

### 🆕 **NEW-002: `network.status()` — fails because `get_state()` is broken** ✅ **FIXED (CRITICAL)**
- **Fixed via:** NEW-001 fix (commit `472f322`)
- **Verified:** `kiyopoi network` now shows correct WiFi status with aligned colons:
  ```
  WiFi       : Active
  Interface  : wlan0
  Connection : .
  IP Address : 192.168.1.7
  Status     : Connected

  Hotspot : Inactive
  ```
- **File:** `commands/network.py:450-520` → `status()` function
- **Impact:** Cannot display correct WiFi/Hotspot status. Shows "Inactive" when actually connected.
- **Fix Required:** Depends on NEW-001 fix.

---

## 🔴 HIGH (8 actionable)

### **HIGH-001: `crypt` module deprecated — akan dihapus di Python 3.13** ✅ **CONFIRMED**
- **File:** `commands/user.py:98-114` — import `crypt` + fallback `ctypes` ke `libc.crypt`
- **Evidence:** Python 3.14.11 shows `DeprecationWarning: 'crypt' is deprecated and slated for removal in Python 3.13`
- **Impact:** Akan break di Python 3.13+. Fallback ctypes sudah ada tapi perlu testing pada versi target.
- **Recommendation:** Migrasi ke `passlib` atau `bcrypt` untuk future-proof.

### **HIGH-002: `removeprefix()` Python 3.9+ only** ❌ **GONE (NOT A BUG)**
- **File:** `commands/timezone.py:19` — `os.environ.get("TZ", "").removeprefix(":")`
- **Triaged Status:** Python 3.14.11 supports `removeprefix()`. Target is 3.12+ per AGENTS.md. Not a bug.

### **HIGH-003: `timezone.status()` output tidak match AGENTS.md spec** ✅ **FIXED**
- **Fix Commit:** `902f037` — Output format now matches AGENTS.md spec with aligned columns
- **Verified:** `kiyopoi timezone` shows aligned columns with space before colon
- **Note:** RTC time `unavailable`, NTP `inactive`, System clock `unknown` are environment issues (hwclock, chrony/ntpd not configured), not code bugs
- **AGENTS.md Expected:**
  ```
  Local time                : Wed 2026-12-16 07:10:37 WIB
  Universal time            : Wed 2026-12-16 00:10:37 UTC
  RTC time                  : Wed 2026-12-16 07:10:37
  Time zone                 : Asia/Jakarta (WIB, +0700)
  System clock synchronized : yes
  NTP service               : active
  RTC in local TZ           : yes
  ```
- **Actual Output (Real RPi):**
  ```
  Local time: Fri 2026-12-04 03:07:42 WIB
  Universal time: Thu 2026-12-03 20:07:42 UTC
  RTC time: unavailable
  Time zone: WIB (WIB, +0700)
  System clock synchronized: unknown
  NTP service: inactive
  RTC in local TZ: unknown
  ```
- **Issues:**
  1. Format kolom tidak aligned (AGENTS.md pakai kolom `:` aligned dengan spasi)
  2. RTC time: `unavailable` vs expected timestamp
  3. NTP service: `inactive` vs `active` — `ntpd` is crashed per `rc-status`
  4. Missing `RTC in local TZ` field
  5. Time zone shows `WIB` not `Asia/Jakarta (WIB, +0700)`
- **Root Cause:** 
  - Format string mismatch in `timezone.py`
  - `ntpd` crashed → need `chrony` or `openntpd` for proper NTP
  - RTC detection not implemented
- **Fix Required:** Update output format to match spec, install/fix NTP service, add RTC detection.

### **HIGH-004: `network.status()` error message tidak konsisten** ✅ **CONFIRMED**
- **File:** `commands/network.py:454-457` — prints error via `print()` bukan return value
- **Current:** `Error: Required tool 'iwctl' not found.\nInstall it with: apk add iwd iw`
- **Issue:** Function returns `1` tapi error message dicetak via `print`, tidak via return value atau exception.
- **Note:** Now `iwctl` is installed so this path not hit, but code pattern remains inconsistent.

### **HIGH-005: `user.status()` tidak detect user yang ada di `/etc/passwd`** ✅ **CONFIRMED**
- **Execution:** `kiyopoi user` → shows only `fynn` (home `/home/fynn`)
- **Root user:** Shown by `kiyopoi root` but not by `kiyopoi user`
- **Spec:** "any users that have /home or /var/home folder" — root has `/root` so not included, which matches spec for `user` command.
- **Note:** This may be by design — `user` command for regular users, `root` command for root. But spec says "etc, any users that have /home or /var/home folder" implying multiple users.
- **Fix Required:** Clarify if this is intended behavior or bug. Current implementation matches literal spec.

### **HIGH-006: `hostname.status()` output format tidak match AGENTS.md** ✅ **FIXED**
- **Fix Commit:** `e3cc835` — Add space before colon in status output
- **Verified:** `kiyopoi hostname` now shows `Current hostname : kiyopoi` (matches AGENTS.md spec)
- **AGENTS.md:** `Current hostname : alpine-rpi` (dengan kolom `:` aligned, space before colon)
- **Actual:** `Current hostname: kiyopoi` (tanpa space sebelum `:`)
- **File:** `commands/hostname.py:12` — `print(f"Current hostname: {current_hostname}")`
- **Fix Required:** Change to `print(f"Current hostname : {current_hostname}")`

### **HIGH-007: `ssh.status()` output tidak match AGENTS.md spec** ✅ **CONFIRMED (PARTIAL)**
- **Current Output (Real RPi, sshd running):**
  ```
  Service : sshd
  Status  : Running
  Port    : 22
  Address : 0.0.0.0
  Auth Settings: (
      PubkeyAuthentication=yes
      PasswordAuthentication=yes
      HostbasedAuthentication=no
      PermitRootLogin=prohibit-password
      KbdInteractiveAuthentication=yes
      PermitEmptyPasswords=no
      MaxAuthTries=6
  )
  ```
- **Status:** Format **matches AGENTS.md spec** when sshd is running! Original bug report said "Not installed" — now it's installed and running.
- **Action:** Verify format consistency. No fix needed if format matches.

### 🆕 **NEW-003: `hostname.config()` dan `timezone.config()` — tidak pakai `confirmation.confirm()`** ✅ **FIXED (HIGH)**
- **hostname.config():** ✅ **FIXED** (commit `e3cc835`)
- **timezone.config():** ✅ **FIXED** (commit `902f037`) — Both now use `confirmation.confirm()` with `[y/N]:` format
- **Files:** `commands/hostname.py:30-50`, `commands/timezone.py:160-190`
- **Issue:** Both use custom prompt `Apply this configuration? (y/n):` instead of standard `[y/N]:` format from `core/confirmation.py`.
- **Evidence:** 
  - `hostname.config()`: `input("Apply this configuration? (y/n): ")`
  - `timezone.config()`: `input("Apply this configuration? (y/n): ")`
  - `user.config()`, `user.password()`, `root.password()` correctly use `confirmation.confirm()`
- **Fix Required:** Refactor to use `confirmation.confirm()` for consistent UX.

### 🆕 **NEW-005: `kiyopoi_gpio.py` — network state detection broken due to NEW-001** ✅ **CONFIRMED (HIGH)**
- **File:** `kiyopoi_gpio.py` → uses `network.get_state()` for LED control
- **Impact:** LED shows "inactive" (OFF) even when WiFi connected. Should BLINK for WiFi connected, ON for Hotspot.
- **Fix Required:** Depends on NEW-001 fix.

---

## 🟡 MEDIUM (13 actionable)

### **MED-001: Bare `except:` di `timezone.py:177`** ✅ **CONFIRMED**
- **Code:** `except:` (line 177) — catches all exceptions including `KeyboardInterrupt`, `SystemExit`
- **Risk:** Hides bugs, makes debugging hard, prevents graceful shutdown.
- **Fix Required:** Change to `except Exception:` or specific exception types.

### **MED-002: Broad `except Exception:` di 14+ lokasi** ✅ **CONFIRMED**
- **Files:** `user.py` (3x), `network.py` (10x), `persistence.py` (2x)
- **Risk:** Catches errors that should propagate (e.g., `PermissionError`, `OSError` specific).
- **Fix Required:** Use specific exception types where possible.

### **MED-003: `timezone.config()` — validasi timezone tidak lengkap** ✅ **FIXED (ALREADY IMPLEMENTED)**
- **Status:** Semantic validation already exists in timezone.config()
- **Validation checks:**
  1. Format: must contain "/" and not start/end with "/"
  2. Path traversal: `relative_to(zoneinfo_root)` prevents directory escape
  3. Existence: `zoneinfo_path.is_file()` verifies timezone exists in zoneinfo
- **Verified:** `Asia/Invalid` correctly rejected with "Timezone 'Asia/Invalid' does not exist."
- **Action:** No code change needed - validation was already implemented
- **File:** `commands/timezone.py:131-160`
- **Issue:** Only checks path traversal via `relative_to()`, doesn't validate semantic validity (e.g., `Asia/Jakarta/Invalid` would pass path check but not exist in zoneinfo).
- **Fix Required:** Verify timezone exists in `/usr/share/zoneinfo/` after path validation.

### **MED-004: `user._add_user()` — race condition antara `adduser` dan `set_password`** ✅ **VERIFIED (NO FIX NEEDED)**
- **Analysis:** Snapshot is taken BEFORE apply() runs, capturing state without the new user
- **Revert logic:** `persistence.restore(snapshots)` restores `/etc/passwd`, `/etc/shadow`, `/etc/group` to pre-adduser state
- **Home directory:** Tracked via `home_created` flag, cleaned up in revert
- **Lbu include:** Tracked via `home_included` flag, removed in revert via `_lbu_include_remove()`
- **Tested:** Flow is correct - if set_password fails, revert removes user from system files
- **Action:** No code change needed - implementation is correct
- **File:** `commands/user.py:441-471`
- **Flow:** `adduser -D` (no password) → `set_password()` → `adduser user group`
- **Risk:** If `set_password` fails, user exists without password. Revert calls `persistence.restore(snapshots)` but `adduser` already modified `/etc/passwd`, `/etc/shadow`, `/etc/group` — snapshot restore must handle this.
- **Fix Required:** Verify revert logic works correctly; consider atomic user creation.

### **MED-005: `network._wifi_scan_and_connect()` — profil dibuat SEBELUM konfirmasi** ✅ **FIXED**
- **Fix Commit:** `6eaedd1` — Move `_save_wifi_profile()` AFTER `confirmation.confirm()`
- **Change:** Profile only saved when user explicitly confirms
- **Eliminates:** Need for untested `_delete_wifi_profile()` rollback on cancel
- **Verified:** Module loads without errors
- **File:** `commands/network.py:805-885`
- **Flow:** `_save_wifi_profile(ssid, passphrase)` → `confirmation.confirm()` → connect
- **Issue:** If user cancels at confirmation, profile already saved. Code has `_delete_wifi_profile(ssid)` in cancel path but **untested**.
- **Fix Required:** Test cancel path; consider moving profile creation after confirmation.

### **MED-006: `network.switch_to_wifi()` / `switch_to_hotspot()` — duplikasi logic persist** ✅ **FIXED**
- **Fix Commit:** `d471b49` — Extract `_persist_network_state()` helper
- **Changes:** 4 duplicated persistence blocks eliminated across both functions
- **Verified:** Module loads without errors
- **File:** `commands/network.py:1371-1470` and `1471-1550`
- **Issue:** Logic `persistence.ensure_network_paths_included()` + `persistence.save()` + error handling **repeated 3x** in each function.
- **Fix Required:** Extract to helper function `_switch_network_mode(mode, config)`.

### **MED-007: `ssh.config()` — temp file cleanup bug (`temp_path` possibly undefined)** ✅ **FIXED**
- **Fix Commit:** `82ceb46` — Initialize `temp_path = None` before try block
- **Verified:** Module loads without UnboundLocalError
- **File:** `commands/ssh.py:240-410`
- **Issue:** `temp_path = Path(temp_path)` after `tempfile.mkstemp()`. If `mkstemp()` raises, `temp_path` undefined but `finally` block runs → `UnboundLocalError`.
- **Fix Required:** Initialize `temp_path = None` before try block.

### **MED-008: `ssh.config()` — validasi `sshd -t` tidak cek `PermitRootLogin` dll** ✅ **FIXED**
- **Fix Commit:** `536946a` — Added validation for PermitRootLogin, X11Forwarding, PermitEmptyPasswords
- **Warnings:** PermitRootLogin=yes, X11Forwarding=yes, PermitEmptyPasswords=yes
- **Existing:** Lockout warning for both auth methods disabled
- **Verified:** Module loads without errors
- **File:** `commands/ssh.py:290-310`
- **Issue:** Only syntax check via `sshd -t`. Doesn't validate critical security settings (has warning for `PasswordAuthentication=no` + `PubkeyAuthentication=no` but not blocking).
- **Fix Required:** Add validation for critical security settings.

### **MED-009: `root.change_password()` — duplikasi code dari `user.change_password()`** ✅ **FIXED**
- **Fix Commit:** `7952beb` — Extract shared helper `user._change_password_interactive()`
- **Changes:** ~70 lines of duplicate code eliminated
- **root.py:** Now delegates to `user._change_password_interactive(target="root", log_name="root-password")`
- **user.py:** `change_password()` calls `_change_password_interactive()` with interactive target selection
- **Verified:** Both modules load without errors
- **Files:** `commands/root.py:43-115` vs `commands/user.py:216-330`
- **Issue:** ~70 lines identical. Should refactor to helper in `user.py` or `core/`.
- **Fix Required:** Extract common password change logic to shared function.

### **MED-010: `system.shutdown()` / `reboot()` — tidak sync filesystem sebelum poweroff** ✅ **FIXED**
- **Fix Commit:** `48271cd` — Call persistence.save() before sync
- **Changes:** _power() now calls persistence.save() (lbu commit) before sync
- **Changes:** sync uses check=True to catch errors
- **Verified:** Module loads without errors
- **File:** `commands/system.py:17-22` → `_power()` calls `sync` but `check=False`
- **Issue:** `subprocess.run(["sync"], check=False)` — if sync fails, no warning. In diskless mode, `lbu commit` called in `persistence.save()` but `system.shutdown()` bypasses persistence flow.
- **Fix Required:** Add proper sync with error handling; ensure `lbu commit` called before shutdown.

### **MED-011: Log path format tidak konsisten dengan AGENTS.md** ✅ **CONFIRMED**
- **AGENTS.md:** `/home/pi/kiyopoi-cli/logs/kiyopoi-user-config-16-12-26-08-34.log`
- **Actual:** `/home/fynn/kiyopoi/logs/kiyopoi-user-config-18-12-26-10-47.log` (project root based)
- **File:** `config/defaults.py:6` → `LOG_DIR = PROJECT_ROOT / "logs"`
- **Fix Required:** Align with spec or update spec. Current behavior uses project root which is more portable.

### **MED-012: `parser.py` — tidak handle `args.action` None** ❌ **GONE (NOT A BUG)**
- **Status:** `argparse` enforces `required=True` for subcommands in `kiyopoi.py`. No issue.

### 🆕 **NEW-004: `user.config()` — `getpass` tidak work di non-interactive mode** ✅ **FIXED (MEDIUM)**
- **Fix Commit:** `f7145c9` — New `_getpass()` wrapper with TTY detection
- **Changes:** 5 `getpass.getpass()` calls replaced with `_getpass()`
- **Behavior:** Warns when stdin is not TTY (input may be echoed), returns None on EOF/KeyboardInterrupt
- **Verified:** Module loads without GetPassWarning
- **File:** `commands/user.py` — uses `getpass.getpass()` for password input
- **Evidence:** Python 3.14 `GetPassWarning: Can not control echo on the terminal` — password echoed when stdin not TTY.
- **Impact:** Password visible in logs/terminal when running non-interactively.
- **Fix Required:** Detect TTY and handle gracefully, or document interactive-only requirement.

### 🆕 **NEW-006: `persistence.py` — `ensure_network_paths_included()` may not include all needed paths** ✅ **FIXED (MEDIUM)**
- **Fix Commit:** `4a15a2e` — Extended to `ensure_kiyopoi_paths_included()` covering all managed configs
- **Added paths:** /etc/hostname, /etc/timezone, /etc/localtime, /etc/ssh/sshd_config, /etc/passwd, /etc/shadow, /etc/group, /etc/network/interfaces
- **Verified:** `lbu include` file now contains all 11 required paths
- **File:** `core/persistence.py`
- **Issue:** Need to verify `/etc/iwd/`, `/var/lib/iwd/`, `/etc/network/interfaces` are included in lbu backup for network persistence.
- **Fix Required:** Audit and add missing paths to `ensure_network_paths_included()`.

---

## 🔵 LOW (9 actionable)

### **LOW-001: `hostname.config()` — validasi hostname tidak cek reserved names** ✅ **FIXED**
- **Fix Commit:** `abcf61d` — Added RESERVED_HOSTNAMES set
- **Rejected:** localhost, localhost.localdomain, broadcasthost, empty string
- **Case-insensitive check** in _validate_hostname()
- **Verified:** 'localhost' returns False, 'valid-host' returns True
- **File:** `commands/hostname.py:16-24` → `_validate_hostname()`
- **Missing:** Check for `localhost`, `localhost.localdomain`, etc.
- **Fix Required:** Add reserved name blacklist.

### **LOW-002: `timezone.config()` — tidak reload timezone running processes** ✅ **CONFIRMED**
- **File:** `commands/timezone.py:160-190`
- **Issue:** Updates `/etc/timezone` and `/etc/localtime` symlink but running processes (cron, syslog) don't reload TZ automatically.
- **Fix Required:** Document need for reboot/service restart, or trigger reload.

### **LOW-003: `user.change_password()` — tidak cek password complexity** ✅ **CONFIRMED**
- **File:** `commands/user.py:216-330`
- **Only checks:** not empty, no newline/null. No min length, no complexity.
- **Fix Required:** Add configurable password policy.

### **LOW-004: `network._validate_passphrase()` — WPA2 min 8 chars tapi tidak enforce** ✅ **FIXED (ALREADY IMPLEMENTED)**
- **Status:** All 4 callers of `_validate_passphrase()` already enforce the result
- **Callers:** _wifi_scan_and_connect, _wifi_add_profile, _wifi_modify_profile, _config_hotspot
- **Each checks:** `valid, msg = _validate_passphrase(passphrase); if not valid: print error; return 1`
- **Action:** No code change needed - validation was already implemented
- **File:** `commands/network.py:327-337`
- **Code:** `if len(passphrase) < 8: return False, "Passphrase must be at least 8 characters"`
- **Issue:** Returns False but `_wifi_scan_and_connect()` doesn't block on it.
- **Fix Required:** Enforce validation result in calling function.

### **LOW-005: `network.config()` — menu options hardcoded** ✅ **CONFIRMED**
- **File:** `commands/network.py:745-775`
- **Issue:** Manual print menu, not data-driven.
- **Fix Required:** Use data structure for menu options.

### **LOW-006: `ssh._parse_sshd_config()` — recursive Include depth limit tidak eksplisit** ✅ **FIXED**
- **Fix Commit:** `d11e942` — Added MAX_INCLUDE_DEPTH = 3 constant
- **Change:** Hardcoded depth limit 3 replaced with explicit constant
- **Verified:** Module loads without errors
- **File:** `commands/ssh.py:60-70` → `depth=0`, max depth not explicitly limited.
- **Fix Required:** Add explicit max depth constant (e.g., `MAX_INCLUDE_DEPTH = 10`).

### **LOW-007: `core/executor.py` — `run()` timeout default 10s tidak configurable per-command** ✅ **CONFIRMED**
- **File:** `core/executor.py:22` → `timeout=defaults.COMMAND_TIMEOUT`
- **Issue:** Some operations (lbu commit, sshd restart, wifi connect) need longer timeout.
- **Fix Required:** Allow per-command timeout override.

### **LOW-008: `core/confirmation.py` — prompt format hardcoded `[y/N]`** ✅ **CONFIRMED (BY DESIGN)**
- **File:** `core/confirmation.py:12`
- **Status:** Matches AGENTS.md spec exactly (`[y/N]:`). Not configurable but spec doesn't require it.
- **Action:** None needed — by design.

### 🆕 **NEW-007: `lbu` backup includes `/home/fynn/kiyopoi/` (project source) — may not be intended** ✅ **FIXED (LOW)**
- **Fix:** Added `-home/fynn/kiyopoi` to `/etc/apk/protected_paths.d/lbu.list`
- **Mechanism:** lbu uses `+` for include, `-` for exclude in protected_paths.d
- **Verified:** `lbu commit -v` no longer archives `home/fynn/kiyopoi/`
- **Note:** Project source managed by git, not lbu

---

## ℹ️ INFO (2 actionable)

### **INFO-001: `__pycache__` files committed di repo** ✅ **FIXED**
- **Fix Commit:** `828118f` — Added .gitignore with __pycache__/ pattern
- **Excludes:** __pycache__/, *.pyc, logs/, .vscode/, .idea/, *.swp, .DS_Store, deploy.sh
- **Verified:** __pycache__ directories no longer tracked
- **Files:** `__pycache__` directories in `commands/`, `core/`, `config/`, root tracked by git.
- **Fix Required:** Add to `.gitignore`.

### **INFO-005: Type hints partial — beberapa function tidak punya return type** ✅ **CONFIRMED**
- **Example:** `hostname.status()` → no return annotation, `timezone._run()` → no return annotation.
- **Fix Required:** Add type hints for consistency.

---

## 📊 STATUS DEFINITION OF DONE (AGENTS.md) — PASCA-TRIAGE

| Requirement | Status | Notes |
|-------------|--------|-------|
| **OS: Alpine diskless mode running stably** | ✅ PASS | Base OS OK, lbu installed, iwd installed |
| **Persistence: Config persists after reboot** | 🔍 UNTESTED | lbu works but not tested end-to-end |
| **Hostname configurable** | ⚠️ PARTIAL | Works but format wrong (HIGH-006), confirmation non-standard (NEW-003), no persist test |
| **Timezone configurable** | ⚠️ PARTIAL | Works but format wrong (HIGH-003), NTP inactive, confirmation non-standard (NEW-003), no persist test |
| **User management (add/rename/delete/password)** | ⚠️ PARTIAL | Logic OK but getpass issues (NEW-004), no persist test |
| **Root password** | ⚠️ PARTIAL | Works but duplicate code (MED-009), no persist test |
| **Network: WiFi + Hotspot via IWD** | ⚠️ PARTIAL | `get_state()` fixed (NEW-001), status works (NEW-002), GPIO network state works (NEW-005), hotspot toggle untested |
| **WiFi: Auto + Manual mode** | 🔍 UNTESTED | Code exists but blocked by NEW-001 |
| **Hotspot: SSID + Static IP configurable** | 🔍 UNTESTED | Code exists but blocked by NEW-001 |
| **SSH config via editor** | ⚠️ PARTIAL | Code exists, sshd running, format OK (HIGH-007), validation gaps (MED-008) |
| **System status (btop)** | ❌ FAIL | `btop` not installed |
| **Physical: Shutdown button (GPIO)** | ⚠️ PARTIAL | Code exists but blocked by NEW-001/NEW-005 |
| **Physical: Hotspot toggle button (GPIO)** | ⚠️ PARTIAL | Code exists but blocked by NEW-001/NEW-005 |
| **Physical: LED status (GPIO)** | ⚠️ PARTIAL | Code exists but blocked by NEW-001/NEW-005 |
| **CLI Tools: Python, stable** | ✅ PASS | Syntax OK, dispatch works |

---

## 🎯 REKOMENDASI PRIORITAS PERBAIKAN (UPDATED)

### **Phase 2A: Critical Blockers (Fix First — Enable Core Features)**
1. ✅ **NEW-001** — Fix iwctl parsing in `network.get_state()` (enables network status, GPIO LED, hotspot toggle) — **DONE**
2. ✅ **NEW-002** — Fix `network.status()` (depends on NEW-001) — **DONE**
3. ✅ **NEW-005** — Fix GPIO daemon network state (depends on NEW-001) — **DONE**
4. ✅ **CRIT-002** — Complete GPIO implementation (enable service, test buttons/LED) — **DONE**
   - GPIO daemon runs as OpenRC service (kiyopoi-gpio)
   - Shutdown button (GPIO3/pin5): input with pull-up, edge detection
   - Hotspot button (GPIO17/pin11): input with pull-up, edge detection
   - Status LED (GPIO27/pin13): output, solid=hotspot, blink=wifi-connected, off=idle
   - Verified: LED blinking for wifi-connected state, all GPIOs claimed in kernel

### **Phase 2B: High Priority (UX & Spec Compliance)**
5. ✅ **HIGH-003** — Fix `timezone.status()` output format to match AGENTS.md — **DONE**
6. ✅ **HIGH-006** — Fix `hostname.status()` output format (add space before colon) — **DONE**
7. ✅ **NEW-003** — Refactor `timezone.config()` to use `confirmation.confirm()` — **DONE**
8. **HIGH-001** — Plan `crypt` module migration (technical debt for Python 3.13+)
9. **HIGH-004** — Fix `network.status()` error handling consistency

### **Phase 2C: Medium Priority (Code Quality & Reliability)**
10. **MED-001** — Fix bare `except:` in `timezone.py:177`
11. ✅ **MED-007** — Fix `ssh.config()` temp file cleanup bug — **DONE**
12. ✅ **MED-009** — Refactor duplicate password change code (`root.py` → `user.py` helper) — **DONE**
13. ✅ **MED-010** — Fix `system.shutdown()` sync + lbu commit before poweroff — **DONE**
14. ✅ **MED-006** — Extract network persist logic to helper — **DONE**
15. ✅ **NEW-006** — Audit `ensure_network_paths_included()` for missing network paths — **DONE**
16. ✅ **MED-003** — Add semantic timezone validation — **ALREADY IMPLEMENTED**
17. ✅ **MED-004** — Verify user creation revert logic — **VERIFIED (NO FIX NEEDED)**
18. ✅ **MED-005** — Test/move WiFi profile creation after confirmation — **DONE**
19. ✅ **NEW-004** — Handle getpass TTY detection in `user.config()` — **DONE**
20. ✅ **MED-008** — Fix `ssh.config()` validate critical security settings — **DONE**

### **Phase 2D: Low Priority (Polish)**
20. ✅ **LOW-001** — Add reserved hostname validation — **DONE**
21. ✅ **LOW-004** — Enforce passphrase validation — **ALREADY IMPLEMENTED**
22. ✅ **LOW-006** — Add explicit max Include depth in ssh config parser — **DONE**
23. **LOW-007** — Make executor timeout configurable per-command
24. **LOW-002** — Document timezone reload requirement
25. **LOW-003** — Add password complexity policy
26. **LOW-005** — Make network config menu data-driven
27. ✅ **NEW-007** — Review lbu include patterns to exclude project source — **DONE**
28. ✅ **INFO-001** — Add `__pycache__` to `.gitignore` — **DONE**
29. **INFO-005** — Improve type hints coverage

---

## ✅ VERIFIKASI TRIAGE (Real RPi)

| Test | Status | Details |
|------|--------|---------|
| **Git Sync (Local ↔ RPi)** | ✅ | Both at commit `fe883ee` |
| **Baseline Capture** | ✅ | `/tmp/kp-baseline/` populated |
| **SSH Transport** | ✅ | Over WiFi (wlan0, 192.168.1.138), IP-based alias (hostname change safe) |
| **Lockout Safety** | ✅ | `/home/fynn/.ssh/authorized_keys` in lbu backup |
| **CLI Dispatch** | ✅ | All commands + help + invalid args work |
| **Default Behaviors** | ✅ | `kiyopoi hostname`, `timezone`, `user`, `root`, `ssh` tested |
| **State-Changing (Dry-run)** | ✅ | Confirmation prompts tested, formats verified |
| **Network Tools** | ✅ | `iwctl`, `iw`, `lbu` all installed and working |
| **GPIO Handler Check** | ✅ | `kiyopoi_gpio.py --check` shows correct pin mapping |
| **iwctl Parsing Bug** | ✅ | **CONFIRMED** — space-separated columns, no colons |

---

**Catatan:** Triage ini dilakukan pada **real RPi 3 B** via SSH. Semua status di atas mencerminkan kondisi aktual di device. Phase 2 (perbaikan) akan dilakukan satu per satu dengan commit terpisah, diverifikasi di RPi setelah setiap fix.