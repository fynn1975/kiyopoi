from datetime import datetime, timezone
import os
from pathlib import Path
import shutil
import subprocess

from core import confirmation
from core import executor
from core import persistence


def _run(*command):
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=3, check=False
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def _timezone_name():
    configured_timezone = os.environ.get("TZ", "").removeprefix(":")
    if configured_timezone:
        zoneinfo = Path("/usr/share/zoneinfo")
        try:
            return str(Path(configured_timezone).resolve().relative_to(zoneinfo))
        except (OSError, ValueError):
            return configured_timezone

    for path in (Path("/etc/timezone"), Path("/etc/TZ")):
        try:
            name = path.read_text().strip()
        except OSError:
            continue
        if name:
            return name

    try:
        localtime = Path("/etc/localtime").resolve()
        zoneinfo = Path("/usr/share/zoneinfo")
        return str(localtime.relative_to(zoneinfo))
    except (OSError, ValueError):
        return "unknown"


def _ntp_service():
    if shutil.which("rc-service") is None:
        return None, "unknown"
    for service in ("chronyd", "ntpd", "openntpd"):
        if _run("rc-service", service, "status") is not None:
            return service, "active"
    return None, "inactive"


def _clock_synchronized(service):
    if service == "chronyd":
        tracking = _run("chronyc", "tracking")
        if tracking:
            for line in tracking.splitlines():
                if line.strip().startswith("Leap status:"):
                    return "yes" if line.split(":", 1)[1].strip() == "Normal" else "no"
    elif service == "openntpd":
        status = _run("ntpctl", "-s", "status")
        if status:
            lowered = status.lower()
            if "clock synced" in lowered or "clock is synced" in lowered:
                return "yes"
            if "clock unsynced" in lowered or "clock is unsynced" in lowered:
                return "no"
    elif service == "ntpd":
        peers = _run("ntpq", "-pn")
        if peers:
            return "yes" if any(line.startswith("*") for line in peers.splitlines()) else "no"
    return "unknown"


def _rtc_time():
    value = _run("hwclock", "--show")
    if value is None:
        return "unavailable"

    formats = (
        "%Y-%m-%d %H:%M:%S.%f%z",
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%a %b %d %H:%M:%S %Y",
    )
    for date_format in formats:
        try:
            clock = datetime.strptime(value, date_format)
        except ValueError:
            continue
        return f"{_format_time(clock)}"
    return value


def _format_time(value):
    weekdays = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    return f"{weekdays[value.weekday()]} {value:%Y-%m-%d %H:%M:%S}"


def _rtc_in_local_timezone():
    try:
        lines = Path("/etc/adjtime").read_text().splitlines()
    except OSError:
        return "unknown"
    if lines:
        if lines[-1].strip() == "LOCAL":
            return "yes"
        if lines[-1].strip() == "UTC":
            return "no"
    return "unknown"


def status() -> int:
    utc_time = datetime.now(timezone.utc)
    local_time = utc_time.astimezone()
    ntp_service, ntp_state = _ntp_service()
    offset = local_time.strftime("%z") or "unknown"
    abbreviation = local_time.tzname() or "unknown"
    timezone_name = _timezone_name()
    if timezone_name == "unknown":
        timezone_name = abbreviation

    # AGENTS.md spec: aligned columns with space before colon
    print(f"Local time                : {_format_time(local_time)} {abbreviation}")
    print(f"Universal time            : {_format_time(utc_time)} UTC")
    print(f"RTC time                  : {_rtc_time()}")
    print(f"Time zone                 : {timezone_name} ({abbreviation}, {offset})")
    print(f"System clock synchronized : {_clock_synchronized(ntp_service)}")
    print(f"NTP service               : {ntp_state}")
    print(f"RTC in local TZ           : {_rtc_in_local_timezone()}")
    return 0

def config() -> int:
    if os.geteuid() != 0:
        print("Error: This command must be run as root.")
        return 1

    current_timezone = _timezone_name()
    print(f"Current timezone : {current_timezone}")
    new_timezone = input("New timezone (e.g., 'America/New_York'): ").strip()
    if not new_timezone:
        print("Error: Timezone cannot be empty.")
        return 1

    # Validate the input format of the new timezone
    if "/" not in new_timezone or new_timezone.startswith("/") or new_timezone.endswith("/"):
        print("Error: Invalid timezone.")
        print("Please use 'Region/City' format.")
        return 1
    # Validate the new timezone
    zoneinfo_root = Path("/usr/share/zoneinfo").resolve()
    zoneinfo_path = (zoneinfo_root / new_timezone).resolve()
    # Check the timezone file location
    try:
        zoneinfo_path.relative_to(Path(zoneinfo_root))
    except ValueError:
        print(f"Error: Invalid timezone '{new_timezone}'.")
        return 1
    # Check if the timezone path is a file
    if not zoneinfo_path.is_file():
        print(f"Error: Timezone '{new_timezone}' does not exist.")
        return 1

    print(f"\nCurrent timezone : {current_timezone}")
    print(f"New timezone : {new_timezone}")
    if not confirmation.confirm():
        print("Configuration aborted.")
        return 1

    try:
        # Update /etc/timezone
        timezone_file_path = Path("/etc/timezone")
        old_timezone = timezone_file_path.read_text().strip() if timezone_file_path.exists() else ""
        timezone_file_path.write_text(new_timezone + "\n")

        # Update /etc/localtime by creating a symlink to the new timezone file
        localtime_path = Path("/etc/localtime")
        old_localtime = None
        if localtime_path.exists() or localtime_path.is_symlink():
            old_localtime = localtime_path.resolve()
            shutil.move(str(localtime_path), str(localtime_path) + ".bak")

        try:
            localtime_path.symlink_to(zoneinfo_path)
        except Exception as e:
            print("Error applying configuration.")
            # Restore the original /etc/loc�time if it was moved
            if (localtime_path.parent / (localtime_path.name + ".bak")).exists():
                shutil.move(str(localtime_path.parent / (localtime_path.name + ".bak")), str(localtime_path))
            if old_timezone:
                timezone_file_path.write_text(old_timezone + "\n")
            return 1

        print("Configuration applied.")

        # Persist configuration
        try:
            persistence.save()
        except Exception as e:
            print("Error saving configuration!")
            log_path = executor.write_log("timezone-config", e)
            print(f"Log: {log_path if log_path else 'unavailable'}")
            print("Reverted.")
            # Revert changes
            if (localtime_path.parent / (localtime_path.name + ".bak")).exists():
                shutil.move(str(localtime_path.parent / (localtime_path.name + ".bak")), str(localtime_path))
            if old_timezone:
                timezone_file_path.write_text(old_timezone + "\n")
            return 1
        print("Configuration saved.")
        return 0

    except Exception as e:
        print(f"Error applying configuration: {e}")
        return 1