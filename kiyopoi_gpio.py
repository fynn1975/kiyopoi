#!/usr/bin/env python3
import argparse
import os
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
import subprocess

try:
    import gpiod
except ImportError:
    gpiod = None


DEFAULTS = {
    "KIYOPOI_ROOT": "/home/pi/kiyopoi-cli",
    "KIYOPOI_GPIO_CHIP": "",
    "KIYOPOI_SHUTDOWN_GPIO": "3",
    "KIYOPOI_HOTSPOT_GPIO": "17",
    "KIYOPOI_LED_GPIO": "27",
    "KIYOPOI_DEBOUNCE_MS": "50",
    "KIYOPOI_SHUTDOWN_HOLD_SECONDS": "0",
    "KIYOPOI_LED_BLINK_INTERVAL": "0.5",
    "KIYOPOI_STATUS_POLL_SECONDS": "3",
    "KIYOPOI_ACTION_TIMEOUT_SECONDS": "60",
}


def _run(*command, timeout=10):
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


def _get_env(name, default):
    value = os.environ.get(name)
    return value if value is not None else default


def _validate_config(config):
    try:
        config["shutdown_gpio"] = int(config["KIYOPOI_SHUTDOWN_GPIO"])
        config["hotspot_gpio"] = int(config["KIYOPOI_HOTSPOT_GPIO"])
        config["led_gpio"] = int(config["KIYOPOI_LED_GPIO"])
        config["debounce_ms"] = int(config["KIYOPOI_DEBOUNCE_MS"])
        config["shutdown_hold_seconds"] = float(config["KIYOPOI_SHUTDOWN_HOLD_SECONDS"])
        config["led_blink_interval"] = float(config["KIYOPOI_LED_BLINK_INTERVAL"])
        config["status_poll_seconds"] = float(config["KIYOPOI_STATUS_POLL_SECONDS"])
        config["action_timeout_seconds"] = float(config["KIYOPOI_ACTION_TIMEOUT_SECONDS"])
    except ValueError as e:
        raise ValueError(f"Invalid numeric value: {e}")

    gpios = [config["shutdown_gpio"], config["hotspot_gpio"], config["led_gpio"]]
    if len(set(gpios)) != 3:
        raise ValueError("GPIO numbers must be distinct")

    for gpio in gpios:
        if gpio < 0 or gpio > 53:
            raise ValueError(f"GPIO {gpio} out of range (0-53)")

    if config["debounce_ms"] < 0:
        raise ValueError("Debounce must be non-negative")
    if config["shutdown_hold_seconds"] < 0:
        raise ValueError("Shutdown hold must be non-negative")
    if config["led_blink_interval"] <= 0:
        raise ValueError("LED blink interval must be positive")
    if config["status_poll_seconds"] <= 0:
        raise ValueError("Status poll interval must be positive")
    if config["action_timeout_seconds"] <= 0:
        raise ValueError("Action timeout must be positive")

    return config


class GPIODBackend:
    def __init__(self, chip_path):
        self.chip_path = chip_path
        self.chip = None
        self.line_requests = {}
        self.v2 = hasattr(gpiod, "request_lines")

    def open(self):
        if self.v2:
            self.chip = gpiod.Chip(self.chip_path)
        else:
            self.chip = gpiod.Chip(self.chip_path)
        return True

    def request_input(self, gpio, name):
        if self.v2:
            config = gpiod.LineSettings()
            config.direction = gpiod.line.Direction.INPUT
            config.bias = gpiod.line.Bias.PULL_UP
            config.edge_detection = gpiod.line.Edge.BOTH
            req = self.chip.request_lines({gpio: config}, consumer=name)
            self.line_requests[name] = req
        else:
            line = self.chip.get_line(gpio)
            line.request(consumer=name, type=gpiod.LINE_REQ_DIR_IN, flags=gpiod.LINE_REQ_FLAG_BIAS_PULL_UP)
            self.line_requests[name] = line

    def request_output(self, gpio, name, initial_value=0):
        if self.v2:
            config = gpiod.LineSettings()
            config.direction = gpiod.line.Direction.OUTPUT
            config.output_value = gpiod.line.Value(initial_value)
            req = self.chip.request_lines({gpio: config}, consumer=name)
            self.line_requests[name] = req
        else:
            line = self.chip.get_line(gpio)
            line.request(consumer=name, type=gpiod.LINE_REQ_DIR_OUT, default_val=initial_value)
            self.line_requests[name] = line

    def read(self, name):
        req = self.line_requests[name]
        if self.v2:
            values = req.get_values()
            # values is a list of Values, index matches gpio offset order
            # We need to map back to gpio - but get_values returns all lines in request
            # For single-line requests, it's just [value]
            return values[0] == gpiod.line.Value.ACTIVE  # ACTIVE = high, button to GND = low when pressed
        else:
            return req.get_value() == 0

    def write(self, name, value):
        req = self.line_requests[name]
        if self.v2:
            req.set_values({req.offsets[0]: gpiod.line.Value(1 if value else 0)})
        else:
            req.set_value(1 if value else 0)

    def wait_for_edge(self, name, timeout_ms):
        req = self.line_requests[name]
        if self.v2:
            # read_edge_events expects max_events as int, not timeout
            # We'll use a short timeout loop instead
            events = req.read_edge_events(1)
            if events:
                return events[0].event_type == gpiod.line.Event.FALLING_EDGE
            return None
        else:
            return req.event_wait(timeout_ms / 1000.0)

    def close(self):
        if self.chip:
            if self.v2:
                for req in self.line_requests.values():
                    if hasattr(req, "release"):
                        req.release()
            else:
                for line in self.line_requests.values():
                    if hasattr(line, "release"):
                        line.release()
            self.chip = None
            self.line_requests = {}


def _find_gpio_chip(preferred=""):
    if preferred:
        try:
            if Path(preferred).exists():
                return preferred
        except PermissionError:
            pass
        return None

    for i in range(8):
        path = f"/dev/gpiochip{i}"
        try:
            if not Path(path).exists():
                continue
        except PermissionError:
            continue
        try:
            if gpiod is None:
                continue
            chip = gpiod.Chip(path)
            info = chip.get_info() if hasattr(chip, "get_info") else None
            if info and "pinctrl-bcm2835" in str(info).lower():
                return path
        except Exception:
            pass

    try:
        if Path("/dev/gpiochip0").exists():
            return "/dev/gpiochip0"
    except PermissionError:
        pass
    return None


class NetworkState:
    def __init__(self, root):
        self.root = root
        self._last_state = "unknown"
        self._failure_streak = 0

    def get_state(self):
        sys.path.insert(0, self.root)
        try:
            from commands import network
            state = network.get_state()
            if state["hotspot_active"]:
                self._last_state = "hotspot"
            elif state["wifi_connected"]:
                self._last_state = "wifi-connected"
            elif state["mode"] == "wifi":
                self._last_state = "wifi-idle"
            else:
                self._last_state = "inactive"
            self._failure_streak = 0
            return self._last_state
        except Exception:
            self._failure_streak += 1
            if self._failure_streak == 1:
                print(f"Warning: Network state detection failed, using last known: {self._last_state}")
            return self._last_state


class ActionRunner:
    def __init__(self, root, config):
        self.root = root
        self.config = config
        self._lock = threading.Lock()
        self._running = False
        self._current_action = None
        self._action_done = threading.Event()
        self._action_result = None

    def run_network_action(self, action):
        with self._lock:
            if self._running:
                return False, "Another action in progress"
            self._running = True
            self._current_action = action
            self._action_done.clear()

        thread = threading.Thread(target=self._execute_action, args=(action,), daemon=True)
        thread.start()
        return True, None

    def _execute_action(self, action):
        try:
            if action == "hotspot":
                cmd = [sys.executable, "kiyopoi.py", "network", "hotspot"]
                stdin_data = ""
            elif action == "wifi":
                cmd = [sys.executable, "kiyopoi.py", "network", "wifi"]
                stdin_data = ""
            else:
                raise ValueError(f"Unknown action: {action}")

            env = os.environ.copy()
            env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

            proc = subprocess.Popen(
                cmd,
                cwd=self.root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                env=env,
            )

            try:
                stdout, stderr = proc.communicate(input=stdin_data, timeout=self.config["action_timeout_seconds"])
            except subprocess.TimeoutExpired:
                proc.kill()
                stdout, stderr = proc.communicate()
                self._action_result = (False, "timeout", stdout or "", stderr or "")
                self._action_done.set()
                self._running = False
                return

            exit_code = proc.returncode
            output = (stdout or "") + (stderr or "")

            success = (exit_code == 0 and "Error" not in output)

            if not success:
                self._write_log(action, exit_code, stdout or "", stderr or "")

            self._action_result = (success, str(exit_code), stdout or "", stderr or "")
        except Exception as e:
            self._action_result = (False, "exception", "", str(e))
            self._write_log(action, -1, "", str(e))
        finally:
            self._action_done.set()
            self._running = False

    def _write_log(self, action, exit_code, stdout, stderr):
        log_dir = Path(self.root) / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%d-%m-%y-%H-%M")
        log_path = log_dir / f"kiyopoi-gpio-{action}-{timestamp}.log"
        try:
            with log_path.open("w") as f:
                f.write(f"Timestamp: {datetime.now().isoformat()}\n")
                f.write(f"Action: {action}\n")
                f.write(f"Exit code: {exit_code}\n")
                f.write(f"Stdout:\n{stdout}\n")
                f.write(f"Stderr:\n{stderr}\n")
        except OSError:
            pass

    def wait_for_completion(self, timeout=15):
        self._action_done.wait(timeout)
        with self._lock:
            running = self._running
            result = self._action_result
            self._current_action = None
        return running, result

    def is_running(self):
        with self._lock:
            return self._running


class GPIOHandler:
    def __init__(self, config):
        self.config = config
        self.root = config["root"]
        self.backend = None
        self.network_state = NetworkState(self.root)
        self.action_runner = ActionRunner(self.root, config)
        self.running = False
        self.shutdown_requested = False

        self.shutdown_seen_high = False
        self.hotspot_seen_high = False
        self.shutdown_press_time = None
        self.hotspot_press_time = None

        self.led_state = "off"
        self.led_target = "off"
        self.blink_phase = False
        self.last_blink_time = 0

        self.last_network_state = "unknown"
        self.last_poll_time = 0
        self.fast_poll_until = 0

    def setup(self):
        if gpiod is None:
            print("Error: GPIO library not found.", file=sys.stderr)
            print("Install it with: apk add libgpiod py3-libgpiod", file=sys.stderr)
            return False

        chip_path = _find_gpio_chip(self.config["KIYOPOI_GPIO_CHIP"])
        if not chip_path:
            print("Error: No suitable GPIO chip found.", file=sys.stderr)
            return False

        self.backend = GPIODBackend(chip_path)
        if not self.backend.open():
            return False

        try:
            self.backend.request_input(self.config["shutdown_gpio"], "shutdown")
            self.backend.request_input(self.config["hotspot_gpio"], "hotspot")
            self.backend.request_output(self.config["led_gpio"], "led", 0)
        except Exception as e:
            print(f"Error requesting GPIO lines: {e}", file=sys.stderr)
            self.cleanup()
            return False

        self._update_led("off")
        return True

    def _update_led(self, state):
        self.led_target = state

    def _set_led_hardware(self, on):
        if self.backend:
            self.backend.write("led", on)

    def _read_button(self, name):
        try:
            return self.backend.read(name)
        except Exception:
            return True

    def _handle_shutdown_button(self, pressed, now):
        if not self.shutdown_seen_high:
            if not pressed:
                self.shutdown_seen_high = True
            return

        if pressed:
            if self.shutdown_press_time is None:
                self.shutdown_press_time = now
            elif self.config["shutdown_hold_seconds"] > 0:
                if now - self.shutdown_press_time >= self.config["shutdown_hold_seconds"]:
                    self._trigger_shutdown()
                    self.shutdown_press_time = None
        else:
            if self.shutdown_press_time is not None:
                if self.config["shutdown_hold_seconds"] == 0:
                    self._trigger_shutdown()
                self.shutdown_press_time = None

    def _handle_hotspot_button(self, pressed, now):
        if not self.hotspot_seen_high:
            if not pressed:
                self.hotspot_seen_high = True
            return

        if pressed:
            if self.hotspot_press_time is None:
                self.hotspot_press_time = now
        else:
            if self.hotspot_press_time is not None:
                if now - self.hotspot_press_time >= self.config["debounce_ms"] / 1000.0:
                    self._trigger_hotspot_toggle()
                self.hotspot_press_time = None

    def _trigger_shutdown(self):
        if self.shutdown_requested:
            return
        self.shutdown_requested = True
        print("Shutdown button pressed, initiating shutdown...")

        if self.action_runner.is_running():
            print("Waiting for network action to complete...")
            still_running, result = self.action_runner.wait_for_completion(15)
            if still_running:
                print("Network action did not complete in time, proceeding with shutdown")

        self._run_shutdown()

    def _run_shutdown(self):
        cmd = [sys.executable, "kiyopoi.py", "system", "shutdown"]
        env = os.environ.copy()
        env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

        proc = subprocess.Popen(
            cmd,
            cwd=self.root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )

        try:
            stdout, stderr = proc.communicate(input="y\n", timeout=30)
            success = proc.returncode == 0 and "Error" not in (stdout + stderr)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
            success = False

        if not success:
            print("CLI shutdown failed, falling back to poweroff")
            self._write_log("shutdown", proc.returncode if 'proc' in locals() else -1, stdout or "", stderr or "")
            subprocess.run(["poweroff"], check=False)
        else:
            print("Shutdown initiated")

    def _trigger_hotspot_toggle(self):
        current = self.last_network_state
        if current == "hotspot":
            action = "wifi"
        else:
            action = "hotspot"

        print(f"Hotspot button pressed, switching to {action}...")

        started, msg = self.action_runner.run_network_action(action)
        if not started:
            print(f"Ignored: {msg}")
            return

        self.fast_poll_until = time.monotonic() + 20

    def _poll_network_state(self, now):
        if now < self.fast_poll_until:
            poll_interval = 1.0
        else:
            poll_interval = self.config["status_poll_seconds"]

        if now - self.last_poll_time < poll_interval:
            return

        self.last_poll_time = now
        state = self.network_state.get_state()
        self.last_network_state = state

        if state == "hotspot":
            self._update_led("on")
        elif state == "wifi-connected":
            self._update_led("blink")
        else:
            self._update_led("off")

    def _update_led_hardware(self, now):
        target = self.led_target
        if target == "on":
            self._set_led_hardware(True)
            self.led_state = "on"
        elif target == "off":
            self._set_led_hardware(False)
            self.led_state = "off"
        elif target == "blink":
            interval = self.config["led_blink_interval"]
            if now - self.last_blink_time >= interval:
                self.blink_phase = not self.blink_phase
                self._set_led_hardware(self.blink_phase)
                self.last_blink_time = now
            self.led_state = "blink"

    def run(self):
        self.running = True
        print("GPIO handler started")
        print(f"Shutdown button: GPIO{self.config['shutdown_gpio']}")
        print(f"Hotspot button: GPIO{self.config['hotspot_gpio']}")
        print(f"LED: GPIO{self.config['led_gpio']}")

        last_poll = 0
        while self.running and not self.shutdown_requested:
            now = time.monotonic()

            shutdown_pressed = self._read_button("shutdown")
            hotspot_pressed = self._read_button("hotspot")

            self._handle_shutdown_button(shutdown_pressed, now)
            self._handle_hotspot_button(hotspot_pressed, now)

            self._poll_network_state(now)
            self._update_led_hardware(now)

            time.sleep(0.05)

        self.cleanup()

    def cleanup(self):
        print("Cleaning up...")
        if self.backend:
            self._set_led_hardware(False)
            self.backend.close()
        self.running = False

    def check_mode(self):
        print(f"KIYOPOI root     : {self.root}")
        print(f"Root source      : {'--root flag' if self.config.get('root_from_flag') else 'KIYOPOI_ROOT environment variable' if self.config.get('root_from_env') else 'Script folder'}")
        print(f"CLI entry point  : {Path(self.root) / 'kiyopoi.py'} ({'found' if (Path(self.root) / 'kiyopoi.py').exists() else 'NOT FOUND'})")
        print(f"GPIO backend     : {'libgpiod v2' if (gpiod and hasattr(gpiod, 'request_lines')) else 'libgpiod v1' if gpiod else 'NOT FOUND'}")

        chip_path = _find_gpio_chip(self.config["KIYOPOI_GPIO_CHIP"])
        print(f"GPIO chip        : {chip_path or 'NOT FOUND'}")

        print(f"Shutdown button  : GPIO{self.config['shutdown_gpio']} (pin {self._gpio_to_pin(self.config['shutdown_gpio'])})")
        print(f"Hotspot button   : GPIO{self.config['hotspot_gpio']} (pin {self._gpio_to_pin(self.config['hotspot_gpio'])})")
        print(f"Hotspot LED      : GPIO{self.config['led_gpio']} (pin {self._gpio_to_pin(self.config['led_gpio'])})")

        state = self.network_state.get_state()
        print(f"Network state    : {state}")

        missing = []
        for f in ["kiyopoi.py", "commands/network.py", "commands/system.py"]:
            if not (Path(self.root) / f).exists():
                missing.append(f)
        if missing:
            for m in missing:
                print(f"Missing: {m}")
            return False
        if gpiod is None:
            print("Error: GPIO library not found.")
            print("Install it with: apk add libgpiod py3-libgpiod")
            return False
        if not chip_path:
            print("Error: No suitable GPIO chip found.")
            return False
        return True

    def _gpio_to_pin(self, gpio):
        pin_map = {3: 5, 17: 11, 27: 13}
        return pin_map.get(gpio, "?")

    def simulate(self):
        print("Simulation mode. Commands: s=shutdown, h=hotspot toggle, q=quit")
        print(f"Initial network state: {self.network_state.get_state()}")

        while True:
            try:
                cmd = input("> ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                print()
                break

            if cmd == "q":
                break
            elif cmd == "s":
                print("DRY RUN: Would run shutdown sequence")
                print("DRY RUN: Would feed 'y\\n' to 'kiyopoi.py system shutdown'")
                print("DRY RUN: Would fall back to poweroff if CLI fails")
            elif cmd == "h":
                current = self.last_network_state or self.network_state.get_state()
                action = "wifi" if current == "hotspot" else "hotspot"
                print(f"DRY RUN: Would switch to {action} (current state: {current})")
                print(f"DRY RUN: Would run 'kiyopoi.py network {action}'")
            else:
                print("Unknown command")


def main():
    parser = argparse.ArgumentParser(prog="kiyopoi_gpio", description="Kiyopoi GPIO Physical Interface Handler")
    parser.add_argument("--root", help="Path to kiyopoi-cli root folder")
    parser.add_argument("--check", action="store_true", help="Validate configuration and exit")
    parser.add_argument("--simulate", action="store_true", help="Run in simulation mode (no GPIO)")

    args = parser.parse_args()

    config = {k: _get_env(k, v) for k, v in DEFAULTS.items()}

    if args.root:
        config["root"] = args.root
        config["root_from_flag"] = True
    elif os.environ.get("KIYOPOI_ROOT"):
        config["root"] = os.environ["KIYOPOI_ROOT"]
        config["root_from_env"] = True
    else:
        config["root"] = str(Path(__file__).resolve().parent)

    try:
        config = _validate_config(config)
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(2)

    required = ["kiyopoi.py", "commands/network.py", "commands/system.py"]
    missing = [f for f in required if not (Path(config["root"]) / f).exists()]
    if missing:
        print(f"Error: Invalid KIYOPOI root '{config['root']}'.", file=sys.stderr)
        for m in missing:
            print(f"Missing: {m}", file=sys.stderr)
        sys.exit(2)

    handler = GPIOHandler(config)

    if args.check:
        ok = handler.check_mode()
        sys.exit(0 if ok else 2)

    if args.simulate:
        handler.simulate()
        sys.exit(0)

    if not handler.setup():
        sys.exit(2)

    def signal_handler(signum, frame):
        handler.running = False

    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    try:
        handler.run()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()