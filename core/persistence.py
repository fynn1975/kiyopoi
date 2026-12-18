import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

from config import defaults
from core import confirmation
from core import executor


def _snapshot_path(path: Path) -> dict:
    """Record the state of a single path."""
    if not path.exists():
        return {"path": str(path), "type": "missing"}
    if path.is_symlink():
        return {
            "path": str(path),
            "type": "symlink",
            "target": os.readlink(path),
        }
    # Regular file
    stat = path.stat()
    return {
        "path": str(path),
        "type": "file",
        "content": path.read_bytes(),
        "mode": stat.st_mode,
        "uid": stat.st_uid,
        "gid": stat.st_gid,
    }


def snapshot(*paths: str | Path) -> list[dict]:
    """Record state of each path for potential rollback."""
    return [_snapshot_path(Path(p)) for p in paths]


def restore(state: list[dict]) -> None:
    """Restore paths to their recorded state."""
    for entry in state:
        path = Path(entry["path"])
        if entry["type"] == "missing":
            if path.exists() or path.is_symlink():
                path.unlink(missing_ok=True)
        elif entry["type"] == "symlink":
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() or path.is_symlink():
                path.unlink()
            path.symlink_to(entry["target"])
        elif entry["type"] == "file":
            path.parent.mkdir(parents=True, exist_ok=True)
            # Atomic write via temp file in same directory
            with tempfile.NamedTemporaryFile(
                mode="wb", dir=path.parent, delete=False
            ) as tmp:
                tmp.write(entry["content"])
                tmp_path = Path(tmp.name)
            try:
                os.chmod(tmp_path, entry["mode"])
                os.chown(tmp_path, entry["uid"], entry["gid"])
                os.replace(tmp_path, path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise


def pending_changes() -> list[str]:
    """Return lines from `lbu status`, filtered."""
    try:
        result = subprocess.run(
            ["lbu", "status"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            return []
        lines = result.stdout.strip().splitlines()
        filtered = [
            line
            for line in lines
            if "__pycache__" not in line and "kiyopoi-cli/logs/" not in line
        ]
        return filtered
    except Exception:
        return []


def _ensure_lbu_include(path: str) -> bool:
    """Ensure a path is in /etc/lbu/include. Returns True if added."""
    include_file = Path("/etc/lbu/include")
    include_file.parent.mkdir(parents=True, exist_ok=True)

    existing = set()
    if include_file.exists():
        existing = set(line.strip() for line in include_file.read_text().splitlines() if line.strip())

    if path not in existing:
        existing.add(path)
        include_file.write_text("\n".join(sorted(existing)) + "\n")
        return True
    return False


def ensure_lbu_include(path: str) -> bool:
    """Public wrapper to ensure a path is in /etc/lbu/include."""
    return _ensure_lbu_include(path)


def ensure_kiyopoi_paths_included() -> None:
    """Ensure all kiyopoi-managed paths are in lbu include list.
    
    This covers network, hostname, timezone, SSH, and user management configs.
    """
    # Network (IWD)
    _ensure_lbu_include("/var/lib/iwd")
    _ensure_lbu_include("/etc/iwd")
    # Network interfaces
    _ensure_lbu_include("/etc/network/interfaces")
    # Hostname
    _ensure_lbu_include("/etc/hostname")
    # Timezone
    _ensure_lbu_include("/etc/timezone")
    _ensure_lbu_include("/etc/localtime")
    # SSH
    _ensure_lbu_include("/etc/ssh/sshd_config")
    # User management
    _ensure_lbu_include("/etc/passwd")
    _ensure_lbu_include("/etc/shadow")
    _ensure_lbu_include("/etc/group")
    # Kiyopoi config
    _ensure_lbu_include("/etc/kiyopoi")


def ensure_network_paths_included() -> None:
    """Backward compatibility wrapper for network-specific paths."""
    ensure_kiyopoi_paths_included()


def save() -> None:
    """Run `lbu commit`."""
    executor.run("lbu", "commit", timeout=defaults.LBU_TIMEOUT)


def apply_and_save(
    name: str, apply: Callable[[], None], revert: Callable[[], None], confirmed: bool = False
) -> bool:
    """Apply changes with confirmation, persistence, and rollback.

    Args:
        name: Name for logging.
        apply: Callable that applies the configuration.
        revert: Callable that reverts the configuration (must be safe after partial apply).
        confirmed: If True, skip confirmation prompt (caller already confirmed).

    Returns:
        True on full success, False otherwise.
    """
    # 1. Check for other unsaved changes
    pending = pending_changes()
    if pending:
        print("Note: other unsaved changes will also be saved:")
        for line in pending:
            print(line)

    # 2. Confirm (unless caller already confirmed)
    if not confirmed:
        if not confirmation.confirm():
            print("Configuration aborted.")
            return False

    # 3. Apply
    try:
        apply()
    except (Exception, KeyboardInterrupt) as e:
        log_path = executor.write_log(name, e)
        # Run revert with SIGINT ignored
        old_handler = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            try:
                revert()
            except Exception as rev_e:
                print("Error reverting configuration!")
                executor.write_log(f"{name}-revert", rev_e)
            else:
                print("Reverted.")
        finally:
            signal.signal(signal.SIGINT, old_handler)
        print("Error applying configuration!")
        print(f"Log: {log_path if log_path else 'unavailable'}")
        return False

    print("Configuration applied.")

    # 4. Save
    try:
        save()
    except (Exception, KeyboardInterrupt) as e:
        log_path = executor.write_log(name, e)
        old_handler = signal.signal(signal.SIGINT, signal.SIG_IGN)
        try:
            try:
                revert()
            except Exception as rev_e:
                print("Error reverting configuration!")
                executor.write_log(f"{name}-revert", rev_e)
            else:
                print("Reverted.")
        finally:
            signal.signal(signal.SIGINT, old_handler)
        print("Error saving configuration!")
        print(f"Log: {log_path if log_path else 'unavailable'}")
        return False

    print("Configuration saved.")
    return True