from __future__ import annotations

from dataclasses import dataclass
import json
import socket
import threading
import time
from typing import Literal

DISCOVERY_PORT = 27184

ConnectionKind = Literal["usb", "wifi", "bluetooth"]
DeviceStatus = Literal["ready", "unauthorized", "offline", "streaming"]


@dataclass(slots=True)
class DiscoveredDevice:
    key: str
    name: str
    connection: ConnectionKind
    address: str
    status: DeviceStatus
    last_seen: float
    device_id: str | None = None
    usb_serial: str | None = None
    session_id: str | None = None


def parse_wifi_beacon(
    raw: bytes,
    sender_ip: str,
    now: float | None = None,
) -> DiscoveredDevice | None:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None

    if not isinstance(data, dict) or data.get("app") != "screenglass":
        return None

    device_id = str(data.get("device_id") or sender_ip)
    name = str(data.get("name") or f"Android ({sender_ip})").strip()
    streaming = bool(data.get("streaming", False))
    ts = now if now is not None else time.monotonic()

    return DiscoveredDevice(
        key=f"wifi:{device_id}",
        name=name,
        connection="wifi",
        address=sender_ip,
        status="streaming" if streaming else "ready",
        last_seen=ts,
        device_id=device_id,
    )


class WifiDiscoveryListener:
    """Escucha beacons UDP en red local (puerto 27184) para detectar teléfonos Wi-Fi."""

    def __init__(self, port: int = DISCOVERY_PORT, ttl_s: float = 7.0) -> None:
        self.port = port
        self.ttl_s = ttl_s
        self._lock = threading.Lock()
        self._devices: dict[str, DiscoveredDevice] = {}
        self._stop_event = threading.Event()
        self._socket: socket.socket | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        sock.bind(("0.0.0.0", self.port))
        sock.settimeout(0.5)
        self._socket = sock

        self._thread = threading.Thread(target=self._listen_loop, name="Screenglass-Discovery", daemon=True)
        self._thread.start()

    def _listen_loop(self) -> None:
        sock = self._socket
        if sock is None:
            return
        while not self._stop_event.is_set():
            try:
                raw, addr = sock.recvfrom(4096)
            except TimeoutError:
                continue
            except OSError:
                break

            sender_ip = str(addr[0])
            device = parse_wifi_beacon(raw, sender_ip)
            if device is not None:
                with self._lock:
                    self._devices[device.key] = device

    def snapshot(self) -> list[DiscoveredDevice]:
        cutoff = time.monotonic() - self.ttl_s
        with self._lock:
            expired = [k for k, d in self._devices.items() if d.last_seen < cutoff]
            for k in expired:
                del self._devices[k]
            return list(self._devices.values())

    def stop(self) -> None:
        self._stop_event.set()
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

