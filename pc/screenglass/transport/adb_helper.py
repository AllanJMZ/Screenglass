from __future__ import annotations

from dataclasses import dataclass
import subprocess
import sys


def _subprocess_kwargs() -> dict[str, object]:
    kwargs: dict[str, object] = {
        "capture_output": True,
        "text": True,
        "timeout": 4.0,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return kwargs


@dataclass(frozen=True, slots=True)
class UsbDevice:
    serial: str
    state: str  # "device", "unauthorized", "offline"
    model: str = ""
    product: str = ""

    @property
    def display_name(self) -> str:
        if self.model:
            return self.model.replace("_", " ")
        if self.product:
            return self.product.replace("_", " ")
        return self.serial


def parse_adb_devices_output(output: str) -> list[UsbDevice]:
    devices: list[UsbDevice] = []
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices") or line.startswith("* "):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        meta: dict[str, str] = {}
        for token in parts[2:]:
            if ":" in token:
                key, value = token.split(":", 1)
                meta[key] = value
        devices.append(
            UsbDevice(
                serial=serial,
                state=state,
                model=meta.get("model", ""),
                product=meta.get("product", ""),
            )
        )
    return devices


class AdbHelper:
    """Detecta teléfonos USB y gestiona túneles `adb reverse` (incluyendo múltiples dispositivos)."""

    def __init__(self, adb_executable: str = "adb") -> None:
        self.adb_executable = adb_executable

    def list_devices(self) -> list[UsbDevice]:
        try:
            proc = subprocess.run(
                [self.adb_executable, "devices", "-l"],
                check=False,
                **_subprocess_kwargs(),
            )
        except (OSError, subprocess.SubprocessError):
            return []

        if proc.returncode != 0:
            return []
        return parse_adb_devices_output(proc.stdout)

    def setup_reverse(self, port: int, serial: str | None = None) -> None:
        cmd = [self.adb_executable]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(["reverse", f"tcp:{port}", f"tcp:{port}"])
        subprocess.run(cmd, check=True, **_subprocess_kwargs())

    def remove_reverse(self, port: int, serial: str | None = None) -> None:
        cmd = [self.adb_executable]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(["reverse", "--remove", f"tcp:{port}"])
        try:
            subprocess.run(cmd, check=False, **_subprocess_kwargs())
        except (OSError, subprocess.SubprocessError):
            pass

    def get_screen_size(self, serial: str | None = None) -> tuple[int, int] | None:
        cmd = [self.adb_executable]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(["shell", "wm", "size"])
        try:
            proc = subprocess.run(cmd, check=False, **_subprocess_kwargs())
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0:
            return None
        for line in reversed(proc.stdout.splitlines()):
            if ":" in line and "x" in line:
                dims = line.split(":", 1)[1].strip()
                parts = dims.split("x")
                if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                    return int(parts[0]), int(parts[1])
        return None

    def send_tap(self, x: int, y: int, serial: str | None = None) -> None:
        self._run_input(["tap", str(x), str(y)], serial=serial)

    def send_swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 200, serial: str | None = None) -> None:
        self._run_input(["swipe", str(x1), str(y1), str(x2), str(y2), str(max(50, duration_ms))], serial=serial)

    def send_keyevent(self, keycode: int, serial: str | None = None) -> None:
        self._run_input(["keyevent", str(keycode)], serial=serial)

    def _run_input(self, args: list[str], serial: str | None = None) -> None:
        cmd = [self.adb_executable]
        if serial:
            cmd.extend(["-s", serial])
        cmd.extend(["shell", "input", *args])
        try:
            subprocess.run(cmd, check=False, **_subprocess_kwargs())
        except (OSError, subprocess.SubprocessError):
            pass
