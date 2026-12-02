from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import sys
from typing import Any

from screenglass.config import DEFAULT_HOST, DEFAULT_PORT, ConnectionMode, ReceiverConfig, RecordingFormat


def default_settings_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "DragonGlass" / "settings.json"
    return Path.home() / ".config" / "dragonglass" / "settings.json"


def _legacy_settings_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "Screenglass" / "settings.json"
    return Path.home() / ".config" / "screenglass" / "settings.json"


def default_recordings_dir() -> Path:
    videos = Path.home() / "Videos"
    if videos.exists():
        return videos / "DragonGlass"
    return Path.home() / "DragonGlassRecordings"


def detect_local_ipv4() -> str:
    """Detecta la IP local IPv4 de la PC en la red LAN sin enviar tráfico externo."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("192.0.2.1", 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass

    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass

    return "127.0.0.1"


def load_settings(path: Path | None = None) -> ReceiverConfig:
    target = path or default_settings_path()
    config = ReceiverConfig(
        host=DEFAULT_HOST,
        port=DEFAULT_PORT,
        mode="tcp",
        recordings_dir=default_recordings_dir(),
        recording_format="mp4",
    )

    if not target.exists():
        if path is None and _legacy_settings_path().exists():
            target = _legacy_settings_path()
        else:
            return config

    try:
        raw: dict[str, Any] = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return config

    host = str(raw.get("host", config.host)).strip() or DEFAULT_HOST
    try:
        port = int(raw.get("port", config.port))
        if not (1 <= port <= 65535):
            port = DEFAULT_PORT
    except (TypeError, ValueError):
        port = DEFAULT_PORT

    raw_mode = str(raw.get("mode", config.mode))
    mode: ConnectionMode = raw_mode if raw_mode in ("tcp", "usb", "bluetooth") else "tcp"  # type: ignore[assignment]

    raw_fmt = str(raw.get("recording_format", config.recording_format))
    rec_format: RecordingFormat = "mkv" if raw_fmt == "mkv" else "mp4"

    raw_dir = raw.get("recordings_dir")
    recordings_dir = Path(str(raw_dir)) if raw_dir else config.recordings_dir

    adb_exec = str(raw.get("adb_executable", config.adb_executable)).strip() or "adb"
    auto_project_usb = bool(raw.get("auto_project_usb", False))

    return ReceiverConfig(
        host=host,
        port=port,
        mode=mode,
        recordings_dir=recordings_dir,
        recording_format=rec_format,
        adb_executable=adb_exec,
        auto_project_usb=auto_project_usb,
    )


def save_settings(config: ReceiverConfig, path: Path | None = None) -> Path:
    target = path or default_settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "host": config.host,
        "port": config.port,
        "mode": config.mode,
        "recordings_dir": str(config.recordings_dir),
        "recording_format": config.recording_format,
        "adb_executable": config.adb_executable,
        "auto_project_usb": config.auto_project_usb,
    }
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return target

