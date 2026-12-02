from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ConnectionMode = Literal["tcp", "usb", "bluetooth"]
RecordingFormat = Literal["mp4", "mkv"]

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 27183


@dataclass(slots=True)
class ReceiverConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    mode: ConnectionMode = "tcp"
    recordings_dir: Path = Path("recordings")
    recording_format: RecordingFormat = "mp4"
    adb_executable: str = "adb"
    auto_project_usb: bool = False
    headless: bool = False
