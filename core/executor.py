import os
import sys
import traceback
from datetime import datetime
from pathlib import Path
import subprocess

from config import defaults


class CommandError(Exception):
    """Exception raised when a command fails."""

    def __init__(self, command, returncode, stderr):
        self.command = command
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(f"Command {' '.join(command)} failed with exit code {returncode}: {stderr}")


def run(*command, input_text=None, timeout=defaults.COMMAND_TIMEOUT):
    """Run a command and return stripped stdout.

    Args:
        *command: Command and arguments as separate strings.
        input_text: Optional string to pass as stdin.
        timeout: Timeout in seconds.

    Returns:
        Stripped stdout string.

    Raises:
        CommandError: On non-zero exit, missing binary, or timeout.
    """
    try:
        result = subprocess.run(
            command,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as e:
        raise CommandError(command, -1, f"Command not found: {e.filename}") from e
    except subprocess.TimeoutExpired as e:
        raise CommandError(command, -1, f"Command timed out after {timeout}s") from e

    if result.returncode != 0:
        stderr = result.stderr.strip() if result.stderr else "(no stderr)"
        raise CommandError(command, result.returncode, stderr)

    return result.stdout.strip() if result.stdout else ""


def require_root() -> bool:
    """Check if running as root."""
    if os.geteuid() == 0:
        return True
    print("Error: This action requires root.")
    return False


def write_log(name: str, error: Exception) -> str | None:
    """Write error details to a log file in LOG_DIR.

    Args:
        name: Log name (command name).
        error: Exception to log.

    Returns:
        Path to the log file, or None if writing failed.
    """
    try:
        defaults.LOG_DIR.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime(defaults.LOG_TIME_FORMAT)
        log_path = defaults.LOG_DIR / f"kiyopoi-{name}-{timestamp}.log"
        with log_path.open("a") as f:
            f.write(f"Timestamp: {datetime.now().isoformat()}\n")
            f.write(f"Error: {error}\n")
            f.write("Traceback:\n")
            traceback.print_exc(file=f)
            if isinstance(error, CommandError):
                f.write(f"Command: {' '.join(error.command)}\n")
                f.write(f"Return code: {error.returncode}\n")
                f.write(f"Stderr: {error.stderr}\n")
        return str(log_path)
    except OSError:
        return None