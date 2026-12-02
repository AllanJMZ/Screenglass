from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
import json
from pathlib import Path
import threading
import time
from typing import Any

from screenglass.clipboard import copy_image_to_clipboard
from screenglass.config import ConnectionMode, ReceiverConfig, RecordingFormat
from screenglass.discovery import DiscoveredDevice, WifiDiscoveryListener
from screenglass.media import DecodedFrame, VideoDecoder, VideoRecorder
from screenglass.protocol import Packet, PacketType
from screenglass.settings import detect_local_ipv4, save_settings
from screenglass.transport import AdbAppProcessRunner, AdbHelper, MultiClientTcpServer
from screenglass.ui.theme import (
    APP_DARK_QSS,
    BG_ELEVATED,
    BG_HOVER,
    BG_SURFACE,
    BG_VOID,
    BORDER_STRONG,
    BORDER_SUBTLE,
    LED_LIVE,
    LED_REC,
    LED_USB,
    LED_WARN,
    LED_WIFI,
    TEXT_DIM,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
    asset_path,
    enable_windows_dark_titlebar,
    make_vector_icon,
    set_windows_app_id,
)

MODE_LABELS: dict[ConnectionMode, str] = {
    "tcp": "Wi-Fi + USB (Automático)",
    "usb": "Solo Cable USB (ADB)",
    "bluetooth": "Bluetooth (RFCOMM)",
}

ADB_KEYCODES: dict[str, int] = {
    "back": 4,
    "home": 3,
    "recents": 187,
    "power": 26,
    "vol_up": 24,
    "vol_down": 25,
    "notifications": 83,
}


@dataclass(slots=True)
class StreamSessionState:
    session_id: str
    peer_ip: str
    device_key: str
    device_id: str
    name: str
    connection: str  # "usb" | "wifi"
    decoder: VideoDecoder
    recorder: VideoRecorder
    lock: threading.Lock = field(default_factory=threading.Lock)
    width: int = 1080
    height: int = 1920
    fps: int = 60
    codec: str = "h264"
    control_ready: bool = False
    live_touch: bool = False
    usb_serial: str | None = None
    source: str = "tcp"


class ScreenViewerApp:
    """
    Aplicación de escritorio Screenglass (PySide6 — Obsidian Studio Dark):
    - Gestor de dispositivos USB y Wi-Fi con tarjetas limpias y auto-proyección USB sin abrir la app en Android.
    - Ventana flotante independiente estilo teléfono por cada dispositivo con barra oscura minimalista,
      íconos vectoriales y control completo con el mouse (clic, arrastrar, scroll, clic derecho = Atrás).
    """

    def __init__(self, config: ReceiverConfig) -> None:
        self.config = config

    def run(self) -> int:
        from PIL import Image
        from PySide6.QtCore import QObject, QPointF, QRect, QSize, Qt, QThread, QTimer, Signal
        from PySide6.QtGui import QAction, QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap
        from PySide6.QtWidgets import (
            QApplication,
            QCheckBox,
            QComboBox,
            QDialog,
            QDialogButtonBox,
            QFileDialog,
            QFormLayout,
            QFrame,
            QHBoxLayout,
            QLabel,
            QLineEdit,
            QMainWindow,
            QPushButton,
            QScrollArea,
            QSizePolicy,
            QSpinBox,
            QStatusBar,
            QVBoxLayout,
            QWidget,
        )

        initial_config = self.config

        class DiscoveryWorker(QThread):
            devices_updated = Signal(list)  # list[DiscoveredDevice]

            def __init__(self, cfg: ReceiverConfig) -> None:
                super().__init__()
                self._cfg = cfg
                self._stop_event = threading.Event()
                self._refresh_event = threading.Event()
                self._adb = AdbHelper(cfg.adb_executable)
                self._wifi = WifiDiscoveryListener()
                self._reversed_serials: set[str] = set()

            def trigger_refresh(self) -> None:
                self._refresh_event.set()

            def stop(self) -> None:
                self._stop_event.set()
                self._refresh_event.set()

            def run(self) -> None:
                wifi_started = False
                try:
                    if self._cfg.mode != "usb":
                        try:
                            self._wifi.start()
                            wifi_started = True
                        except OSError:
                            wifi_started = False

                    while not self._stop_event.is_set():
                        discovered: list[DiscoveredDevice] = []
                        now = time.monotonic()

                        usb_devices = self._adb.list_devices()
                        active_usb_serials: set[str] = set()
                        for usb in usb_devices:
                            active_usb_serials.add(usb.serial)
                            if usb.state == "device":
                                status = "ready"
                                if usb.serial not in self._reversed_serials:
                                    try:
                                        self._adb.setup_reverse(self._cfg.port, serial=usb.serial)
                                        self._reversed_serials.add(usb.serial)
                                    except Exception:
                                        pass
                            elif usb.state == "unauthorized":
                                status = "unauthorized"
                            else:
                                status = "offline"

                            discovered.append(
                                DiscoveredDevice(
                                    key=f"usb:{usb.serial}",
                                    name=usb.display_name,
                                    connection="usb",
                                    address=usb.serial,
                                    status=status,
                                    last_seen=now,
                                    usb_serial=usb.serial,
                                )
                            )

                        self._reversed_serials.intersection_update(active_usb_serials)

                        if wifi_started:
                            discovered.extend(self._wifi.snapshot())

                        self.devices_updated.emit(discovered)

                        self._refresh_event.wait(timeout=2.0)
                        self._refresh_event.clear()
                finally:
                    if wifi_started:
                        self._wifi.stop()
                    for serial in list(self._reversed_serials):
                        self._adb.remove_reverse(self._cfg.port, serial=serial)
                    self._reversed_serials.clear()

        class StreamHub(QObject):
            stream_started = Signal(str, dict)  # device_key, info
            frame_available = Signal(str)  # device_key (coalesced, 1 slot per device)
            stream_ended = Signal(str)  # device_key
            error_occurred = Signal(str)

            def __init__(self) -> None:
                super().__init__()
                self._server: MultiClientTcpServer | None = None
                self._sessions_lock = threading.Lock()
                self._sessions_by_id: dict[str, StreamSessionState] = {}
                self._sessions_by_key: dict[str, StreamSessionState] = {}
                self._adb_runners: dict[str, AdbAppProcessRunner] = {}
                self._frame_lock = threading.Lock()
                self._latest_frames: dict[str, DecodedFrame] = {}
                self._frame_notified: set[str] = set()
                self._cfg: ReceiverConfig = replace(initial_config)
                self._adb_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="Screenglass-AdbInput")
                self._adb_sizes: dict[str, tuple[int, int]] = {}

            def publish_frame(self, device_key: str, frame: DecodedFrame) -> None:
                """Guarda solo el último fotograma por dispositivo para evitar acumulación de RAM a 60-120 FPS."""
                should_emit = False
                with self._frame_lock:
                    self._latest_frames[device_key] = frame
                    if device_key not in self._frame_notified:
                        self._frame_notified.add(device_key)
                        should_emit = True
                if should_emit:
                    self.frame_available.emit(device_key)

            def take_latest_frame(self, device_key: str) -> DecodedFrame | None:
                with self._frame_lock:
                    self._frame_notified.discard(device_key)
                    return self._latest_frames.pop(device_key, None)

            def clear_frame_slot(self, device_key: str) -> None:
                with self._frame_lock:
                    self._frame_notified.discard(device_key)
                    self._latest_frames.pop(device_key, None)

            def start(self, cfg: ReceiverConfig) -> None:
                self.stop()
                self._cfg = replace(cfg)
                server = MultiClientTcpServer(host=cfg.host, port=cfg.port)
                self._server = server
                try:
                    server.start(
                        on_connect=self._on_connect,
                        on_packet=self._on_packet,
                        on_disconnect=self._on_disconnect,
                        on_error=self._on_error,
                    )
                except OSError as exc:
                    self.error_occurred.emit(f"No se pudo abrir el puerto {cfg.port}: {exc}")

            def update_recording_defaults(self, cfg: ReceiverConfig) -> None:
                self._cfg = replace(cfg)
                with self._sessions_lock:
                    for state in self._sessions_by_id.values():
                        with state.lock:
                            if not state.recorder.is_recording:
                                state.recorder.output_dir = cfg.recordings_dir
                                state.recorder.recording_format = cfg.recording_format

            def start_adb_direct_stream(self, serial: str, display_name: str) -> str:
                """Inicia nuestro motor propio Kotlin UsbMirrorServer vía app_process (sin screenrecord)."""
                device_key = f"usb:{serial}"

                with self._sessions_lock:
                    if device_key in self._adb_runners:
                        return device_key
                    runner = AdbAppProcessRunner(
                        serial=serial,
                        port=self._cfg.port,
                        server_jar=asset_path("dragonglass-server.jar"),
                        adb_executable=self._cfg.adb_executable,
                    )
                    self._adb_runners[device_key] = runner

                def _on_ended() -> None:
                    with self._sessions_lock:
                        self._adb_runners.pop(device_key, None)

                def _on_error(msg: str) -> None:
                    self.error_occurred.emit(msg)

                runner.start(on_ended=_on_ended, on_error=_on_error)
                return device_key

            def stop_adb_direct_stream(self, device_key: str) -> None:
                with self._sessions_lock:
                    runner = self._adb_runners.pop(device_key, None)
                    state = self._sessions_by_key.get(device_key)
                if state is not None and self._server is not None:
                    self._server.send_packet(state.session_id, PacketType.STOP, b"")
                if runner is not None:
                    runner.stop()

            def has_adb_direct_stream(self, device_key: str) -> bool:
                with self._sessions_lock:
                    return device_key in self._adb_runners

            def send_control(
                self,
                device_key: str,
                command: dict[str, Any],
                usb_serial: str | None = None,
            ) -> str:
                with self._sessions_lock:
                    state = self._sessions_by_key.get(device_key)

                cmd_name = str(command.get("cmd", ""))
                action = str(command.get("action", ""))

                if state is not None and self._server is not None:
                    payload = json.dumps(command).encode("utf-8")
                    if state.control_ready or (cmd_name == "key" and action in ("vol_up", "vol_down")):
                        self._server.send_packet(state.session_id, PacketType.CONTROL, payload)
                        return "tcp"

                    if usb_serial:
                        self._dispatch_adb_control(usb_serial, command)
                        return "adb"

                    self._server.send_packet(state.session_id, PacketType.CONTROL, payload)
                    return "needs_accessibility"

                if usb_serial:
                    self._dispatch_adb_control(usb_serial, command)
                    return "adb"

                return "offline"

            def _dispatch_adb_control(self, serial: str, command: dict[str, Any]) -> None:
                adb = AdbHelper(self._cfg.adb_executable)

                def _run() -> None:
                    cmd_name = str(command.get("cmd", ""))
                    if cmd_name == "key":
                        keycode = ADB_KEYCODES.get(str(command.get("action", "")))
                        if keycode is not None:
                            adb.send_keyevent(keycode, serial=serial)
                        return

                    size = self._adb_sizes.get(serial)
                    if size is None:
                        size = adb.get_screen_size(serial=serial) or (1080, 2340)
                        self._adb_sizes[serial] = size
                    w, h = size

                    if cmd_name == "tap":
                        x = int(round(float(command.get("x", 0.5)) * w))
                        y = int(round(float(command.get("y", 0.5)) * h))
                        adb.send_tap(x, y, serial=serial)
                    elif cmd_name == "swipe":
                        x1 = int(round(float(command.get("x1", 0.5)) * w))
                        y1 = int(round(float(command.get("y1", 0.5)) * h))
                        x2 = int(round(float(command.get("x2", 0.5)) * w))
                        y2 = int(round(float(command.get("y2", 0.5)) * h))
                        dur = int(command.get("duration_ms", 200))
                        adb.send_swipe(x1, y1, x2, y2, duration_ms=dur, serial=serial)

                self._adb_executor.submit(_run)

            def toggle_recording(
                self,
                device_key: str,
                format_override: RecordingFormat | None = None,
            ) -> tuple[bool, Path | None]:
                with self._sessions_lock:
                    state = self._sessions_by_key.get(device_key)
                if state is None:
                    return False, None

                with state.lock:
                    if state.recorder.is_recording:
                        saved = state.recorder.stop()
                        return False, saved
                    state.recorder.output_dir = self._cfg.recordings_dir
                    state.recorder.recording_format = format_override or self._cfg.recording_format
                    target = state.recorder.start(
                        width=state.width,
                        height=state.height,
                        fps=state.fps,
                        codec_name=state.codec,
                        device_tag=state.name,
                    )
                    return True, target

            def stop_recording(self, device_key: str) -> Path | None:
                with self._sessions_lock:
                    state = self._sessions_by_key.get(device_key)
                if state is None:
                    return None
                with state.lock:
                    if state.recorder.is_recording:
                        return state.recorder.stop()
                return None

            def is_recording(self, device_key: str) -> bool:
                with self._sessions_lock:
                    state = self._sessions_by_key.get(device_key)
                if state is None:
                    return False
                with state.lock:
                    return state.recorder.is_recording

            def _on_connect(self, session_id: str, peer_ip: str) -> None:
                is_usb = peer_ip in ("127.0.0.1", "::1")
                conn = "usb" if is_usb else "wifi"
                key = f"stream:{session_id}"
                state = StreamSessionState(
                    session_id=session_id,
                    peer_ip=peer_ip,
                    device_key=key,
                    device_id="",
                    name=f"Android ({'USB' if is_usb else peer_ip})",
                    connection=conn,
                    decoder=VideoDecoder("h264"),
                    recorder=VideoRecorder(
                        output_dir=self._cfg.recordings_dir,
                        recording_format=self._cfg.recording_format,
                    ),
                )
                with self._sessions_lock:
                    self._sessions_by_id[session_id] = state
                    self._sessions_by_key[key] = state

            def _on_packet(self, session_id: str, packet: Packet) -> None:
                with self._sessions_lock:
                    state = self._sessions_by_id.get(session_id)
                if state is None:
                    return

                if packet.packet_type == PacketType.HELLO:
                    meta = packet.decode_json()
                    old_key = state.device_key
                    device_id = str(meta.get("device_id") or "")
                    usb_serial = str(meta.get("usb_serial") or "")
                    mode_str = str(meta.get("mode") or "")
                    is_usb = mode_str == "usb" or bool(usb_serial) or state.peer_ip in ("127.0.0.1", "::1")
                    conn = "usb" if is_usb else "wifi"
                    if is_usb and usb_serial:
                        new_key = f"usb:{usb_serial}"
                    elif conn == "wifi" and device_id:
                        new_key = f"wifi:{device_id}"
                    else:
                        new_key = f"{conn}:{device_id or state.session_id}"

                    state.device_id = device_id
                    state.usb_serial = usb_serial or None
                    state.name = str(meta.get("device") or state.name).strip()
                    state.connection = conn
                    state.width = int(meta.get("width", state.width))
                    state.height = int(meta.get("height", state.height))
                    state.fps = int(meta.get("fps", state.fps))
                    state.codec = str(meta.get("codec", "h264"))
                    state.control_ready = bool(meta.get("control_ready", False))
                    state.live_touch = bool(meta.get("live_touch", False))
                    state.device_key = new_key
                    state.decoder.reset(state.codec)

                    with self._sessions_lock:
                        self._sessions_by_key.pop(old_key, None)
                        self._sessions_by_key[new_key] = state

                    self.stream_started.emit(
                        new_key,
                        {
                            "session_id": session_id,
                            "device_id": device_id,
                            "name": state.name,
                            "connection": conn,
                            "address": "USB" if is_usb else state.peer_ip,
                            "width": state.width,
                            "height": state.height,
                            "fps": state.fps,
                            "codec": state.codec,
                            "control_ready": state.control_ready,
                            "live_touch": state.live_touch,
                            "source": "tcp",
                        },
                    )

                elif packet.packet_type == PacketType.VIDEO_CONFIG:
                    with state.lock:
                        state.recorder.update_codec_config(packet.payload)
                    state.decoder.feed_codec_config(packet.payload)

                elif packet.packet_type in (PacketType.VIDEO_FRAME, PacketType.VIDEO_KEYFRAME):
                    is_keyframe = packet.packet_type == PacketType.VIDEO_KEYFRAME
                    with state.lock:
                        if state.recorder.is_recording:
                            state.recorder.write_encoded_packet(
                                packet.payload,
                                pts_us=packet.timestamp_us,
                                is_keyframe=is_keyframe,
                            )
                    for frame in state.decoder.decode(packet.payload, pts_us=packet.timestamp_us):
                        state.width = frame.width
                        state.height = frame.height
                        self.publish_frame(state.device_key, frame)

                elif packet.packet_type == PacketType.STOP:
                    pass

            def _on_disconnect(self, session_id: str) -> None:
                with self._sessions_lock:
                    state = self._sessions_by_id.pop(session_id, None)
                    if state is not None and self._sessions_by_key.get(state.device_key) is state:
                        self._sessions_by_key.pop(state.device_key, None)
                if state is None:
                    return

                state.decoder.close()
                with state.lock:
                    if state.recorder.is_recording:
                        state.recorder.stop()
                self.clear_frame_slot(state.device_key)
                self.stream_ended.emit(state.device_key)

            def _on_error(self, session_id: str, error: Exception) -> None:
                self.error_occurred.emit(f"Sesión {session_id}: {error}")

            def stop(self) -> None:
                with self._sessions_lock:
                    runners = list(self._adb_runners.values())
                    self._adb_runners.clear()
                for runner in runners:
                    runner.stop()

                if self._server is not None:
                    self._server.stop()
                    self._server = None

                with self._sessions_lock:
                    states = list(self._sessions_by_id.values())
                    self._sessions_by_id.clear()
                    self._sessions_by_key.clear()
                for state in states:
                    state.decoder.close()
                    with state.lock:
                        if state.recorder.is_recording:
                            state.recorder.stop()

            def shutdown(self) -> None:
                self.stop()
                self._adb_executor.shutdown(wait=False)

        class VideoCanvasWidget(QWidget):
            """Lienzo interactivo sin bordes con soporte de toque/arrastre en vivo y toast flotante oscuro."""

            touch_down = Signal(float, float)
            touch_move = Signal(float, float)
            touch_up = Signal(float, float)
            tap_triggered = Signal(float, float)
            swipe_triggered = Signal(float, float, float, float, int)
            right_clicked = Signal()

            def __init__(self, parent: QWidget | None = None) -> None:
                super().__init__(parent)
                self._pixmap: QPixmap | None = None
                self._placeholder = "Iniciando motor de video..."
                self._live_touch: bool = False
                self._press_pos: QPointF | None = None
                self._press_norm: tuple[float, float] | None = None
                self._press_time: float = 0.0
                self._last_move_emit: float = 0.0
                self._toast_text: str = ""

                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

                self._toast_timer = QTimer(self)
                self._toast_timer.setSingleShot(True)
                self._toast_timer.timeout.connect(self._clear_toast)

            def set_live_touch(self, enabled: bool) -> None:
                self._live_touch = enabled

            def set_pixmap(self, pixmap: QPixmap) -> None:
                self._pixmap = pixmap
                self.update()

            def set_placeholder(self, text: str) -> None:
                self._pixmap = None
                self._placeholder = text
                self.update()

            def show_toast(self, message: str, duration_ms: int = 2400) -> None:
                self._toast_text = message
                self._toast_timer.start(duration_ms)
                self.update()

            def _clear_toast(self) -> None:
                self._toast_text = ""
                self.update()

            def _video_rect(self) -> QRect:
                if self._pixmap is None or self._pixmap.isNull():
                    return self.rect()
                pw = self._pixmap.width()
                ph = self._pixmap.height()
                ww = max(1, self.width())
                wh = max(1, self.height())
                scale = min(ww / pw, wh / ph)
                tw = int(round(pw * scale))
                th = int(round(ph * scale))
                return QRect((ww - tw) // 2, (wh - th) // 2, tw, th)

            def _to_normalized(self, pos: QPointF) -> tuple[float, float] | None:
                rect = self._video_rect()
                if rect.width() <= 0 or rect.height() <= 0:
                    return None
                if not rect.contains(int(pos.x()), int(pos.y())):
                    return None
                return (
                    max(0.0, min(1.0, (pos.x() - rect.x()) / rect.width())),
                    max(0.0, min(1.0, (pos.y() - rect.y()) / rect.height())),
                )

            def paintEvent(self, event: Any) -> None:  # noqa: N802
                painter = QPainter(self)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                painter.fillRect(self.rect(), QColor("#060709"))

                if self._pixmap is not None and not self._pixmap.isNull():
                    painter.drawPixmap(self._video_rect(), self._pixmap)
                else:
                    painter.setPen(QColor(TEXT_SECONDARY))
                    painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self._placeholder)

                if self._toast_text:
                    metrics = painter.fontMetrics()
                    text_w = min(self.width() - 28, metrics.horizontalAdvance(self._toast_text) + 26)
                    box_h = 28
                    box = QRect((self.width() - text_w) // 2, max(10, self.height() - box_h - 14), text_w, box_h)
                    painter.setPen(QColor(BORDER_STRONG))
                    painter.setBrush(QColor(19, 21, 27, 232))
                    painter.drawRoundedRect(box, 14, 14)
                    painter.setPen(QColor(TEXT_PRIMARY))
                    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, self._toast_text)

                painter.end()

            def mousePressEvent(self, event: Any) -> None:  # noqa: N802
                if event.button() == Qt.MouseButton.RightButton:
                    self.right_clicked.emit()
                    return
                if event.button() == Qt.MouseButton.LeftButton:
                    pos = event.position()
                    norm = self._to_normalized(pos)
                    if norm is not None:
                        self._press_pos = pos
                        self._press_norm = norm
                        self._press_time = time.monotonic()
                        self._last_move_emit = self._press_time
                        if self._live_touch:
                            self.touch_down.emit(norm[0], norm[1])

            def mouseMoveEvent(self, event: Any) -> None:  # noqa: N802
                if not self._live_touch or self._press_norm is None:
                    return
                now = time.monotonic()
                if now - self._last_move_emit < 0.016:  # ~60 Hz
                    return
                rect = self._video_rect()
                if rect.width() <= 0 or rect.height() <= 0:
                    return
                pos = event.position()
                nx = max(0.0, min(1.0, (pos.x() - rect.x()) / rect.width()))
                ny = max(0.0, min(1.0, (pos.y() - rect.y()) / rect.height()))
                self._last_move_emit = now
                self.touch_move.emit(nx, ny)

            def mouseReleaseEvent(self, event: Any) -> None:  # noqa: N802
                if event.button() != Qt.MouseButton.LeftButton or self._press_pos is None or self._press_norm is None:
                    return

                end_pos = event.position()
                start_pos = self._press_pos
                x1, y1 = self._press_norm
                self._press_pos = None
                self._press_norm = None

                rect = self._video_rect()
                if rect.width() <= 0 or rect.height() <= 0:
                    return
                x2 = max(0.0, min(1.0, (end_pos.x() - rect.x()) / rect.width()))
                y2 = max(0.0, min(1.0, (end_pos.y() - rect.y()) / rect.height()))

                if self._live_touch:
                    self.touch_up.emit(x2, y2)
                    return

                dist = ((end_pos.x() - start_pos.x()) ** 2 + (end_pos.y() - start_pos.y()) ** 2) ** 0.5
                if dist < 10.0:
                    self.tap_triggered.emit(x1, y1)
                else:
                    dur = max(90, min(900, int((time.monotonic() - self._press_time) * 1000)))
                    self.swipe_triggered.emit(x1, y1, x2, y2, dur)

            def wheelEvent(self, event: Any) -> None:  # noqa: N802
                delta_y = event.angleDelta().y()
                if delta_y == 0:
                    return
                cx, cy = self._to_normalized(event.position()) or (0.5, 0.5)
                step = 0.22
                if delta_y > 0:
                    y1 = max(0.15, cy - step / 2)
                    y2 = min(0.88, y1 + step)
                else:
                    y1 = min(0.85, cy + step / 2)
                    y2 = max(0.12, y1 - step)
                self.swipe_triggered.emit(cx, y1, cx, y2, 160)

        class ProjectionWindow(QMainWindow):
            """Ventana flotante Obsidian Dark por dispositivo con barra táctil de íconos vectoriales."""

            window_closed = Signal(str)
            record_requested = Signal(str, str)
            control_requested = Signal(str, dict)

            def __init__(
                self,
                device_key: str,
                title: str,
                badge: str,
                default_format: RecordingFormat,
            ) -> None:
                super().__init__()
                self.device_key = device_key
                self._device_title = title
                self._badge = badge
                self._recording_format: RecordingFormat = default_format
                self._latest_frame: DecodedFrame | None = None
                self._fps_window_start = time.monotonic()
                self._fps_counter = 0
                self._is_recording = False
                self._auto_fitted = False

                short_name = self._short_name(title)
                self.setWindowTitle(f"{short_name} — DragonGlass")
                self.resize(370, 770)
                self.setMinimumSize(240, 380)

                central = QWidget(self)
                central.setStyleSheet(f"background-color: {BG_VOID};")
                self.setCentralWidget(central)
                root = QVBoxLayout(central)
                root.setContentsMargins(0, 0, 0, 0)
                root.setSpacing(0)

                # 1. Barra superior Obsidian Matte (36px)
                self._top_bar = QFrame(central)
                self._top_bar.setFixedHeight(38)
                self._top_bar.setStyleSheet(
                    f"QFrame {{ background-color: {BG_SURFACE}; border-bottom: 1px solid {BORDER_SUBTLE}; }}"
                )
                top_layout = QHBoxLayout(self._top_bar)
                top_layout.setContentsMargins(10, 4, 8, 4)
                top_layout.setSpacing(5)

                self._led = QLabel("●", self._top_bar)
                self._led.setStyleSheet(f"color: {LED_LIVE}; font-size: 9px; border: none;")
                top_layout.addWidget(self._led)

                self._title_label = QLabel(short_name, self._top_bar)
                self._title_label.setToolTip(f"{title} ({badge})")
                self._title_label.setStyleSheet(
                    f"color: {TEXT_PRIMARY}; font-weight: 600; font-size: 12px; border: none;"
                )
                top_layout.addWidget(self._title_label)

                mode_short = "USB" if "USB" in badge.upper() else "WI-FI"
                pill_color = LED_USB if mode_short == "USB" else LED_WIFI
                self._mode_pill = QLabel(mode_short, self._top_bar)
                self._mode_pill.setStyleSheet(
                    f"color: {pill_color}; background-color: {BG_ELEVATED}; "
                    f"border: 1px solid {BORDER_SUBTLE}; border-radius: 4px; "
                    f"padding: 1px 5px; font-size: 9px; font-weight: 600;"
                )
                top_layout.addWidget(self._mode_pill)

                self._fps_label = QLabel("", self._top_bar)
                self._fps_label.setStyleSheet(f"color: {TEXT_DIM}; font-size: 10px; border: none;")
                top_layout.addWidget(self._fps_label)
                top_layout.addStretch(1)

                self._tool_btn_style = (
                    f"QPushButton {{ background-color: {BG_ELEVATED}; border: 1px solid {BORDER_SUBTLE}; "
                    f"border-radius: 6px; padding: 0px; }}"
                    f"QPushButton:hover {{ background-color: {BG_HOVER}; border-color: {BORDER_STRONG}; }}"
                    f"QPushButton:checked {{ background-color: #2A2212; border-color: {LED_USB}; }}"
                )

                def _make_tool_btn(icon_name: str, tip: str, checkable: bool = False) -> QPushButton:
                    btn = QPushButton(self._top_bar)
                    btn.setFixedSize(26, 26)
                    btn.setIcon(make_vector_icon(icon_name, TEXT_PRIMARY, 14))
                    btn.setIconSize(QSize(14, 14))
                    btn.setToolTip(tip)
                    btn.setCheckable(checkable)
                    btn.setStyleSheet(self._tool_btn_style)
                    top_layout.addWidget(btn)
                    return btn

                self._pin_btn = _make_tool_btn("pin", "Siempre encima (Ctrl+T)", checkable=True)
                self._pin_btn.toggled.connect(self._on_toggle_always_on_top)

                self._rec_btn = _make_tool_btn("record", "Grabar / Detener (Ctrl+R)")
                self._rec_btn.clicked.connect(self._on_toggle_record)

                self._snap_btn = _make_tool_btn("camera", "Captura al portapapeles (Ctrl+C)")
                self._snap_btn.clicked.connect(self._on_copy_screenshot)

                self._vol_down_btn = _make_tool_btn("vol_down", "Bajar volumen")
                self._vol_down_btn.clicked.connect(lambda: self._emit_key("vol_down"))

                self._vol_up_btn = _make_tool_btn("vol_up", "Subir volumen")
                self._vol_up_btn.clicked.connect(lambda: self._emit_key("vol_up"))

                self._fit_btn = _make_tool_btn("fit", "Ajustar proporción exacta (Ctrl+1)")
                self._fit_btn.clicked.connect(self.fit_to_aspect_ratio)

                self._power_btn = _make_tool_btn("power", "Encender / Bloquear pantalla")
                self._power_btn.clicked.connect(lambda: self._emit_key("power"))

                root.addWidget(self._top_bar)

                # 2. Lienzo de video edge-to-edge
                self._canvas = VideoCanvasWidget(central)
                self._canvas.touch_down.connect(
                    lambda x, y: self.control_requested.emit(self.device_key, {"cmd": "touch_down", "x": x, "y": y})
                )
                self._canvas.touch_move.connect(
                    lambda x, y: self.control_requested.emit(self.device_key, {"cmd": "touch_move", "x": x, "y": y})
                )
                self._canvas.touch_up.connect(
                    lambda x, y: self.control_requested.emit(self.device_key, {"cmd": "touch_up", "x": x, "y": y})
                )
                self._canvas.tap_triggered.connect(
                    lambda x, y: self.control_requested.emit(self.device_key, {"cmd": "tap", "x": x, "y": y})
                )
                self._canvas.swipe_triggered.connect(
                    lambda x1, y1, x2, y2, dur: self.control_requested.emit(
                        self.device_key,
                        {"cmd": "swipe", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration_ms": dur},
                    )
                )
                self._canvas.right_clicked.connect(lambda: self._emit_key("back"))
                root.addWidget(self._canvas, 1)

                # 3. Dock de navegación inferior minimalista (vectorial)
                self._nav_bar = QFrame(central)
                self._nav_bar.setFixedHeight(36)
                self._nav_bar.setStyleSheet(
                    f"QFrame {{ background-color: {BG_SURFACE}; border-top: 1px solid {BORDER_SUBTLE}; }}"
                )
                nav_layout = QHBoxLayout(self._nav_bar)
                nav_layout.setContentsMargins(24, 3, 24, 3)
                nav_layout.setSpacing(12)

                nav_btn_style = (
                    f"QPushButton {{ background: transparent; border: none; border-radius: 6px; padding: 4px; }}"
                    f"QPushButton:hover {{ background-color: {BG_ELEVATED}; }}"
                )
                for icon_name, tip, act_name in (
                    ("back", "Atrás (Esc / Clic derecho)", "back"),
                    ("home", "Inicio", "home"),
                    ("recents", "Apps recientes", "recents"),
                ):
                    nb = QPushButton(self._nav_bar)
                    nb.setIcon(make_vector_icon(icon_name, TEXT_SECONDARY, 15))
                    nb.setIconSize(QSize(15, 15))
                    nb.setToolTip(tip)
                    nb.setStyleSheet(nav_btn_style)
                    nb.clicked.connect(lambda _checked=False, a=act_name: self._emit_key(a))
                    nav_layout.addWidget(nb, 1)

                root.addWidget(self._nav_bar)

                self._add_shortcut("Ctrl+C", self._on_copy_screenshot)
                self._add_shortcut("Ctrl+R", self._on_toggle_record)
                self._add_shortcut("Ctrl+1", self.fit_to_aspect_ratio)
                self._add_shortcut("Ctrl+T", lambda: self._pin_btn.setChecked(not self._pin_btn.isChecked()))
                self._add_shortcut("F11", self._on_toggle_fullscreen)
                self._add_shortcut("Ctrl+H", self._on_toggle_chrome)
                self._add_shortcut("Escape", lambda: self._emit_key("back"))

                enable_windows_dark_titlebar(self)

            @staticmethod
            def _short_name(name: str) -> str:
                return name.replace("samsung ", "").replace("Samsung ", "").strip()

            def _add_shortcut(self, key_seq: str, slot: Any) -> None:
                act = QAction(self)
                act.setShortcut(QKeySequence(key_seq))
                act.triggered.connect(slot)
                self.addAction(act)

            def _emit_key(self, action: str) -> None:
                self.control_requested.emit(self.device_key, {"cmd": "key", "action": action})

            def update_identity(self, title: str, badge: str) -> None:
                self._device_title = title
                self._badge = badge
                short_name = self._short_name(title)
                self._title_label.setText(short_name)
                self._title_label.setToolTip(f"{title} ({badge})")
                self.setWindowTitle(f"{short_name} — DragonGlass")

            def set_live_touch(self, enabled: bool) -> None:
                self._canvas.set_live_touch(enabled)

            def set_recording_format(self, fmt: RecordingFormat) -> None:
                self._recording_format = fmt

            def set_recording(self, recording: bool) -> None:
                self._is_recording = recording
                if recording:
                    self._led.setStyleSheet(f"color: {LED_REC}; font-size: 9px; border: none;")
                    self._rec_btn.setIcon(make_vector_icon("stop", "#FFFFFF", 13))
                    self._rec_btn.setStyleSheet(
                        f"QPushButton {{ background-color: {LED_REC}; border: 1px solid #F87171; border-radius: 6px; }}"
                    )
                else:
                    self._led.setStyleSheet(f"color: {LED_LIVE}; font-size: 9px; border: none;")
                    self._rec_btn.setIcon(make_vector_icon("record", TEXT_PRIMARY, 14))
                    self._rec_btn.setStyleSheet(self._tool_btn_style)

            def show_status(self, message: str, timeout_ms: int = 2400) -> None:
                self._canvas.show_toast(message, duration_ms=max(1200, timeout_ms))

            def set_waiting_message(self, text: str) -> None:
                self._latest_frame = None
                self._fps_label.setText("")
                self._canvas.set_placeholder(text)

            def update_frame(self, frame: DecodedFrame) -> None:
                self._latest_frame = frame
                rgb = frame.rgb
                bytes_per_line = int(rgb.strides[0])
                qimage = QImage(
                    rgb.data,
                    frame.width,
                    frame.height,
                    bytes_per_line,
                    QImage.Format.Format_RGB888,
                )
                self._canvas.set_pixmap(QPixmap.fromImage(qimage))

                if not self._auto_fitted and not self.isFullScreen() and not self.isMaximized():
                    self._auto_fitted = True
                    self.fit_to_aspect_ratio()

                self._fps_counter += 1
                now = time.monotonic()
                elapsed = now - self._fps_window_start
                if elapsed >= 1.0:
                    fps = self._fps_counter / elapsed
                    self._fps_counter = 0
                    self._fps_window_start = now
                    self._fps_label.setText(f"{fps:.0f} fps")

            def fit_to_aspect_ratio(self) -> None:
                if self._latest_frame is None or self.isFullScreen() or self.isMaximized():
                    return
                fw = max(1, self._latest_frame.width)
                fh = max(1, self._latest_frame.height)

                chrome_h = (
                    (self._top_bar.height() if self._top_bar.isVisible() else 0)
                    + (self._nav_bar.height() if self._nav_bar.isVisible() else 0)
                )
                screen = self.screen() or QApplication.primaryScreen()
                avail = screen.availableGeometry() if screen is not None else None
                max_w = int(avail.width() * 0.85) if avail is not None else 1280
                max_h = int(avail.height() * 0.86) - chrome_h if avail is not None else 780

                desired_h = min(max(440, self._canvas.height()), max_h)
                desired_w = int(round(desired_h * (fw / fh)))
                if desired_w > max_w:
                    desired_w = max_w
                    desired_h = int(round(desired_w * (fh / fw)))

                self.resize(max(260, desired_w), max(380, desired_h + chrome_h))

            def _on_copy_screenshot(self) -> None:
                if self._latest_frame is None:
                    self._canvas.show_toast("Aún no hay fotogramas para capturar")
                    return
                try:
                    image = Image.fromarray(self._latest_frame.rgb)
                    copy_image_to_clipboard(image)
                    self._canvas.show_toast("Captura copiada al portapapeles")
                except Exception as exc:
                    self._canvas.show_toast(f"Error al copiar: {exc}", 3500)

            def _on_toggle_record(self) -> None:
                self.record_requested.emit(self.device_key, self._recording_format)

            def _on_toggle_always_on_top(self, checked: bool) -> None:
                was_visible = self.isVisible()
                self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, checked)
                if was_visible:
                    self.show()
                    enable_windows_dark_titlebar(self)
                self._canvas.show_toast("Fijada siempre encima" if checked else "Ventana normal")

            def _on_toggle_fullscreen(self) -> None:
                if self.isFullScreen():
                    self.showNormal()
                else:
                    self.showFullScreen()

            def _on_toggle_chrome(self) -> None:
                show = not self._top_bar.isVisible()
                self._top_bar.setVisible(show)
                self._nav_bar.setVisible(show)

            def closeEvent(self, event: Any) -> None:  # noqa: N802
                self.window_closed.emit(self.device_key)
                super().closeEvent(event)

        class DeviceCardWidget(QFrame):
            """Tarjeta minimalista Obsidian Dark para cada teléfono detectado."""

            action_clicked = Signal(str)

            def __init__(
                self,
                device_key: str,
                name: str,
                connection: str,
                subtitle: str,
                status: str,
                is_open: bool,
            ) -> None:
                super().__init__()
                self.device_key = device_key
                self.setStyleSheet(
                    f"DeviceCardWidget {{ background-color: {BG_SURFACE}; border: 1px solid {BORDER_SUBTLE}; "
                    f"border-radius: 10px; }}"
                    f"DeviceCardWidget:hover {{ background-color: {BG_ELEVATED}; border-color: {BORDER_STRONG}; }}"
                )

                row = QHBoxLayout(self)
                row.setContentsMargins(12, 10, 12, 10)
                row.setSpacing(10)

                icon_box = QLabel(self)
                icon_box.setFixedSize(34, 34)
                icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
                icon_color = LED_USB if connection == "usb" else LED_WIFI
                icon_box.setPixmap(make_vector_icon(connection, icon_color, 17).pixmap(17, 17))
                icon_box.setStyleSheet(
                    f"background-color: {BG_VOID}; border: 1px solid {BORDER_SUBTLE}; border-radius: 8px;"
                )
                row.addWidget(icon_box)

                text_col = QVBoxLayout()
                text_col.setSpacing(2)
                text_col.setContentsMargins(0, 0, 0, 0)

                title_row = QHBoxLayout()
                title_row.setSpacing(6)
                title_row.setContentsMargins(0, 0, 0, 0)

                led_color = (
                    LED_LIVE
                    if status == "streaming"
                    else (LED_USB if status == "ready" and connection == "usb" else (LED_WIFI if status == "ready" else LED_WARN))
                )
                led = QLabel("●", self)
                led.setStyleSheet(f"color: {led_color}; font-size: 9px;")
                name_lbl = QLabel(name, self)
                name_lbl.setStyleSheet(f"color: {TEXT_PRIMARY}; font-weight: 600; font-size: 13px;")
                title_row.addWidget(led)
                title_row.addWidget(name_lbl)
                title_row.addStretch(1)
                text_col.addLayout(title_row)

                sub_lbl = QLabel(subtitle, self)
                sub_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
                text_col.addWidget(sub_lbl)

                row.addLayout(text_col, 1)

                btn = QPushButton("Detener" if is_open else "▶ Ver", self)
                btn.setFixedHeight(28)
                if not is_open and status in ("streaming", "ready"):
                    btn.setProperty("variant", "primary")
                btn.setEnabled(status != "unauthorized" and status != "offline")
                btn.clicked.connect(lambda: self.action_clicked.emit(self.device_key))
                row.addWidget(btn)

        class SettingsDialog(QDialog):
            def __init__(self, current: ReceiverConfig, parent: QMainWindow) -> None:
                super().__init__(parent)
                self.setWindowTitle("Configuración — DragonGlass")
                self.setMinimumWidth(460)
                enable_windows_dark_titlebar(self)

                layout = QVBoxLayout(self)
                layout.setContentsMargins(18, 18, 18, 18)
                layout.setSpacing(14)

                form = QFormLayout()
                form.setSpacing(10)

                local_ip = detect_local_ipv4()
                ip_row = QHBoxLayout()
                self._ip_info = QLabel(f"<b>{local_ip}</b>")
                copy_btn = QPushButton("Copiar IP", self)
                copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(local_ip))
                ip_row.addWidget(self._ip_info, 1)
                ip_row.addWidget(copy_btn)
                form.addRow("IP local Wi-Fi:", ip_row)

                self._auto_usb_check = QCheckBox("Abrir pantalla automáticamente al conectar por USB (sin abrir app)", self)
                self._auto_usb_check.setChecked(current.auto_project_usb)
                form.addRow("", self._auto_usb_check)

                self._mode_combo = QComboBox(self)
                self._mode_keys: list[ConnectionMode] = ["tcp", "usb", "bluetooth"]
                for key in self._mode_keys:
                    self._mode_combo.addItem(MODE_LABELS[key], key)
                self._mode_combo.setCurrentIndex(self._mode_keys.index(current.mode))
                form.addRow("Modo de detección:", self._mode_combo)

                self._host_input = QLineEdit(current.host, self)
                form.addRow("IP de escucha:", self._host_input)

                self._port_spin = QSpinBox(self)
                self._port_spin.setRange(1, 65535)
                self._port_spin.setValue(current.port)
                form.addRow("Puerto:", self._port_spin)

                self._format_combo = QComboBox(self)
                self._format_combo.addItems(["mp4", "mkv"])
                self._format_combo.setCurrentText(current.recording_format)
                form.addRow("Formato grabación:", self._format_combo)

                rec_row = QHBoxLayout()
                self._rec_dir_input = QLineEdit(str(current.recordings_dir), self)
                browse_btn = QPushButton("Examinar", self)
                browse_btn.clicked.connect(self._browse_recordings_dir)
                rec_row.addWidget(self._rec_dir_input, 1)
                rec_row.addWidget(browse_btn)
                form.addRow("Carpeta videos:", rec_row)

                self._adb_input = QLineEdit(current.adb_executable, self)
                form.addRow("Ejecutable ADB:", self._adb_input)

                layout.addLayout(form)

                buttons = QDialogButtonBox(
                    QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
                    parent=self,
                )
                save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
                save_btn.setText("Guardar y aplicar")
                save_btn.setProperty("variant", "primary")
                buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
                buttons.accepted.connect(self.accept)
                buttons.rejected.connect(self.reject)
                layout.addWidget(buttons)

            def _browse_recordings_dir(self) -> None:
                chosen = QFileDialog.getExistingDirectory(
                    self,
                    "Seleccionar carpeta de grabaciones",
                    self._rec_dir_input.text(),
                )
                if chosen:
                    self._rec_dir_input.setText(chosen)

            def build_config(self, base: ReceiverConfig) -> ReceiverConfig:
                selected_mode: ConnectionMode = self._mode_combo.currentData()
                selected_fmt: RecordingFormat = "mkv" if self._format_combo.currentText() == "mkv" else "mp4"
                return replace(
                    base,
                    mode=selected_mode,
                    host=self._host_input.text().strip() or "0.0.0.0",
                    port=int(self._port_spin.value()),
                    recording_format=selected_fmt,
                    recordings_dir=Path(self._rec_dir_input.text().strip() or str(base.recordings_dir)),
                    adb_executable=self._adb_input.text().strip() or "adb",
                    auto_project_usb=bool(self._auto_usb_check.isChecked()),
                )

        class HubWindow(QMainWindow):
            """Centro de control Obsidian Dark: detecta USB/Wi-Fi y lanza ventanas flotantes."""

            def __init__(self) -> None:
                super().__init__()
                self.setWindowTitle("DragonGlass")
                self.resize(410, 620)
                self.setMinimumSize(360, 480)
                enable_windows_dark_titlebar(self)

                self._config = replace(initial_config)
                self._discovered: dict[str, DiscoveredDevice] = {}
                self._active_streams: dict[str, dict[str, Any]] = {}
                self._windows: dict[str, ProjectionWindow] = {}
                self._dismissed_usb_serials: set[str] = set()
                self._warned_accessibility: set[str] = set()
                self._shutting_down = False

                self._hub = StreamHub()
                self._hub.stream_started.connect(self._on_stream_started)
                self._hub.frame_available.connect(self._on_frame_available)
                self._hub.stream_ended.connect(self._on_stream_ended)
                self._hub.error_occurred.connect(self._on_error)

                self._discovery_worker: DiscoveryWorker | None = None

                central = QWidget(self)
                self.setCentralWidget(central)
                root = QVBoxLayout(central)
                root.setContentsMargins(16, 14, 16, 12)
                root.setSpacing(12)

                # Encabezado minimalista con logo DragonGlass
                header = QHBoxLayout()
                header.setSpacing(8)
                logo_file = asset_path("dragonglass.png")
                if logo_file.exists():
                    logo_lbl = QLabel(self)
                    logo_pix = QPixmap(str(logo_file)).scaled(
                        26,
                        26,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    logo_lbl.setPixmap(logo_pix)
                    header.addWidget(logo_lbl)

                brand = QLabel("DRAGONGLASS", self)
                brand.setStyleSheet(
                    f"color: {TEXT_PRIMARY}; font-size: 13px; font-weight: 700; letter-spacing: 2px;"
                )
                header.addWidget(brand)
                header.addStretch(1)

                self._format_combo = QComboBox(self)
                self._format_combo.addItems(["mp4", "mkv"])
                self._format_combo.setCurrentText(self._config.recording_format)
                self._format_combo.setFixedHeight(28)
                self._format_combo.setFixedWidth(68)
                self._format_combo.setToolTip("Formato de grabación sin recodificación")
                self._format_combo.currentTextChanged.connect(self._on_format_changed)
                header.addWidget(self._format_combo)

                refresh_btn = QPushButton(self)
                refresh_btn.setFixedSize(28, 28)
                refresh_btn.setIcon(make_vector_icon("refresh", TEXT_PRIMARY, 14))
                refresh_btn.setToolTip("Actualizar lista")
                refresh_btn.clicked.connect(self._on_manual_refresh)
                header.addWidget(refresh_btn)

                settings_btn = QPushButton(self)
                settings_btn.setFixedSize(28, 28)
                settings_btn.setIcon(make_vector_icon("settings", TEXT_PRIMARY, 14))
                settings_btn.setToolTip("Configuración (Ctrl+,)")
                settings_btn.clicked.connect(self._on_open_settings)
                header.addWidget(settings_btn)

                root.addLayout(header)

                # Tarjeta de estado de conexión + Auto-USB
                info_card = QFrame(self)
                info_card.setStyleSheet(
                    f"QFrame {{ background-color: {BG_SURFACE}; border: 1px solid {BORDER_SUBTLE}; border-radius: 10px; }}"
                )
                info_layout = QVBoxLayout(info_card)
                info_layout.setContentsMargins(12, 10, 12, 10)
                info_layout.setSpacing(8)

                ip_row = QHBoxLayout()
                ip_row.setSpacing(6)
                wifi_ico = QLabel(info_card)
                wifi_ico.setPixmap(make_vector_icon("wifi", LED_WIFI, 14).pixmap(14, 14))
                self._ip_label = QLabel("", info_card)
                self._ip_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px;")

                copy_btn = QPushButton("Copiar", info_card)
                copy_btn.setIcon(make_vector_icon("copy", TEXT_PRIMARY, 12))
                copy_btn.setIconSize(QSize(12, 12))
                copy_btn.setFixedHeight(24)
                copy_btn.clicked.connect(self._on_copy_pc_ip)

                ip_row.addWidget(wifi_ico)
                ip_row.addWidget(self._ip_label, 1)
                ip_row.addWidget(copy_btn)
                info_layout.addLayout(ip_row)

                self._auto_usb_toggle = QCheckBox("Auto-proyectar al conectar USB (sin abrir app)", info_card)
                self._auto_usb_toggle.setChecked(self._config.auto_project_usb)
                self._auto_usb_toggle.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
                self._auto_usb_toggle.toggled.connect(self._on_auto_usb_toggled)
                info_layout.addWidget(self._auto_usb_toggle)

                root.addWidget(info_card)

                # Sección de dispositivos
                sec_row = QHBoxLayout()
                sec_lbl = QLabel("DISPOSITIVOS", self)
                sec_lbl.setStyleSheet(
                    f"color: {TEXT_DIM}; font-size: 10px; font-weight: 700; letter-spacing: 1.2px;"
                )
                self._count_lbl = QLabel("0 activos", self)
                self._count_lbl.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
                sec_row.addWidget(sec_lbl)
                sec_row.addStretch(1)
                sec_row.addWidget(self._count_lbl)
                root.addLayout(sec_row)

                # Scroll area con tarjetas personalizadas
                self._scroll = QScrollArea(self)
                self._scroll.setWidgetResizable(True)
                self._cards_host = QWidget()
                self._cards_layout = QVBoxLayout(self._cards_host)
                self._cards_layout.setContentsMargins(0, 0, 0, 0)
                self._cards_layout.setSpacing(8)
                self._cards_layout.addStretch(1)
                self._scroll.setWidget(self._cards_host)
                root.addWidget(self._scroll, 1)

                # Footer de acciones rápidas
                footer = QHBoxLayout()
                footer.setSpacing(8)
                open_all_btn = QPushButton("Proyectar todos", self)
                open_all_btn.clicked.connect(self._on_open_all_devices)
                close_all_btn = QPushButton("Cerrar ventanas", self)
                close_all_btn.setProperty("variant", "ghost")
                close_all_btn.clicked.connect(self._on_close_all_windows)
                footer.addWidget(open_all_btn, 1)
                footer.addWidget(close_all_btn)
                root.addLayout(footer)

                self._status_bar = QStatusBar(self)
                self.setStatusBar(self._status_bar)

                settings_shortcut = QAction(self)
                settings_shortcut.setShortcut(QKeySequence("Ctrl+,"))
                settings_shortcut.triggered.connect(self._on_open_settings)
                self.addAction(settings_shortcut)

                self._refresh_pc_info()
                self._restart_services()

            def _refresh_pc_info(self) -> None:
                local_ip = detect_local_ipv4()
                self._ip_label.setText(f"Wi-Fi  <b>{local_ip}:{self._config.port}</b>")

            def _restart_services(self) -> None:
                self._stop_services()
                self._hub.start(self._config)
                worker = DiscoveryWorker(replace(self._config))
                worker.devices_updated.connect(self._on_devices_discovered)
                self._discovery_worker = worker
                worker.start()
                self._status_bar.showMessage(f"Escuchando en :{self._config.port} (USB automático + Wi-Fi)")

            def _stop_services(self) -> None:
                if self._discovery_worker is not None:
                    self._discovery_worker.stop()
                    self._discovery_worker.wait(2000)
                    self._discovery_worker = None
                self._hub.stop()

            def _find_usb_serial_for_device(self, device_key: str) -> str | None:
                dev = self._discovered.get(device_key)
                if dev is not None and dev.usb_serial:
                    return dev.usb_serial

                ready_usb = [
                    d
                    for d in self._discovered.values()
                    if d.connection == "usb" and d.status == "ready" and d.usb_serial
                ]
                if not ready_usb:
                    return None

                stream_info = self._active_streams.get(device_key)
                if stream_info:
                    stream_name = str(stream_info.get("name", "")).lower()
                    for usb_dev in ready_usb:
                        if usb_dev.name.lower() in stream_name or stream_name in usb_dev.name.lower():
                            return usb_dev.usb_serial

                if len(ready_usb) == 1:
                    return ready_usb[0].usb_serial
                return None

            def _on_auto_usb_toggled(self, checked: bool) -> None:
                self._config.auto_project_usb = checked
                save_settings(self._config)
                if checked:
                    self._dismissed_usb_serials.clear()
                    self._maybe_auto_project_usb()

            def _on_copy_pc_ip(self) -> None:
                local_ip = detect_local_ipv4()
                QApplication.clipboard().setText(local_ip)
                self._status_bar.showMessage(f"IP copiada: {local_ip}", 2500)

            def _on_manual_refresh(self) -> None:
                self._dismissed_usb_serials.clear()
                if self._discovery_worker is not None:
                    self._discovery_worker.trigger_refresh()
                self._status_bar.showMessage("Buscando dispositivos USB y Wi-Fi...", 2000)

            def _on_devices_discovered(self, devices: list[DiscoveredDevice]) -> None:
                self._discovered = {d.key: d for d in devices}

                # Si se desconectó un cable USB, limpiar su estado de "cerrado manualmente" para que al reconectarlo vuelva a abrirse
                current_usb_serials = {d.usb_serial for d in devices if d.usb_serial}
                self._dismissed_usb_serials.intersection_update(current_usb_serials)

                self._maybe_auto_project_usb()
                self._rebuild_cards()

            def _maybe_auto_project_usb(self) -> None:
                if not self._config.auto_project_usb:
                    return
                for dev in self._discovered.values():
                    if dev.connection != "usb" or dev.status != "ready" or not dev.usb_serial:
                        continue
                    if dev.usb_serial in self._dismissed_usb_serials:
                        continue
                    if dev.key in self._windows or dev.key in self._active_streams:
                        continue
                    # Evitar duplicar si el mismo teléfono ya está transmitiendo por Wi-Fi
                    already_streaming_same = any(
                        dev.name.lower() in str(info.get("name", "")).lower()
                        for info in self._active_streams.values()
                    )
                    if already_streaming_same:
                        continue
                    self._hub.start_adb_direct_stream(dev.usb_serial, dev.name)

            def _on_stream_started(self, device_key: str, info: dict[str, Any]) -> None:
                self._active_streams[device_key] = info
                self._warned_accessibility.discard(device_key)
                conn = str(info.get("connection", "wifi"))
                addr = str(info.get("address", ""))
                name = str(info.get("name", device_key))
                badge = "USB" if conn == "usb" else f"Wi-Fi • {addr}"

                win = self._open_or_focus_window(device_key, name, badge)
                win.set_live_touch(bool(info.get("live_touch", False)))
                win.show_status(f"Conectado ({badge})", 2000)
                self._rebuild_cards()
                self._status_bar.showMessage(f"Proyectando: {name}", 3500)

            def _on_frame_available(self, device_key: str) -> None:
                frame = self._hub.take_latest_frame(device_key)
                if frame is None:
                    return
                win = self._windows.get(device_key)
                if win is not None:
                    win.update_frame(frame)

            def _on_stream_ended(self, device_key: str) -> None:
                info = self._active_streams.pop(device_key, None)
                win = self._windows.get(device_key)
                if win is not None:
                    win.set_recording(False)
                    win.set_waiting_message("Transmisión detenida.")
                self._rebuild_cards()
                if info:
                    self._status_bar.showMessage(f"Desconectado: {info.get('name', device_key)}", 3000)

            def _open_or_focus_window(self, device_key: str, name: str, badge: str) -> ProjectionWindow:
                existing = self._windows.get(device_key)
                if existing is not None:
                    existing.update_identity(name, badge)
                    existing.showNormal()
                    existing.raise_()
                    existing.activateWindow()
                    return existing

                win = ProjectionWindow(
                    device_key=device_key,
                    title=name,
                    badge=badge,
                    default_format=self._config.recording_format,
                )
                win.window_closed.connect(self._on_projection_window_closed)
                win.record_requested.connect(self._on_window_record_requested)
                win.control_requested.connect(self._on_window_control_requested)
                win.set_recording(self._hub.is_recording(device_key))

                offset = len(self._windows) * 34
                win.move(self.x() + self.width() + 18 + offset, max(20, self.y() + offset))

                self._windows[device_key] = win
                win.show()
                win.raise_()
                win.activateWindow()
                return win

            def _on_card_action(self, device_key: str) -> None:
                # Si ya está abierta la ventana, cerrarla (y detener stream USB directo si aplica)
                if device_key in self._windows:
                    win = self._windows.pop(device_key)
                    if device_key.startswith("usb:"):
                        self._dismissed_usb_serials.add(device_key.split(":", 1)[1])
                        self._hub.stop_adb_direct_stream(device_key)
                    win.close()
                    self._rebuild_cards()
                    return

                # Si es un dispositivo USB listo, abrir ventana de inmediato y lanzar UsbMirrorServer vía app_process
                dev = self._discovered.get(device_key)
                if dev is not None and dev.connection == "usb" and dev.usb_serial and dev.status == "ready":
                    self._dismissed_usb_serials.discard(dev.usb_serial)
                    self._open_or_focus_window(device_key, dev.name, "USB")
                    self._hub.start_adb_direct_stream(dev.usb_serial, dev.name)
                    self._rebuild_cards()
                    return

                # Si es Wi-Fi o ya transmitiendo, abrir su ventana
                rows = {r[0]: r for r in self._merged_devices()}
                meta = rows.get(device_key)
                if meta is not None:
                    _, name, conn, addr, _status = meta
                    badge = "USB" if conn == "usb" else f"Wi-Fi • {addr}"
                    self._open_or_focus_window(device_key, name, badge)
                    self._rebuild_cards()

            def _on_window_control_requested(self, device_key: str, command: dict[str, Any]) -> None:
                usb_serial = self._find_usb_serial_for_device(device_key)
                via = self._hub.send_control(device_key, command, usb_serial=usb_serial)
                if via == "needs_accessibility" and device_key not in self._warned_accessibility:
                    self._warned_accessibility.add(device_key)
                    win = self._windows.get(device_key)
                    if win is not None:
                        win.show_status("Activa 'Control con mouse' en Android", 3800)

            def _on_projection_window_closed(self, device_key: str) -> None:
                if self._shutting_down:
                    return
                self._windows.pop(device_key, None)
                saved = self._hub.stop_recording(device_key)
                if self._hub.has_adb_direct_stream(device_key):
                    if device_key.startswith("usb:"):
                        self._dismissed_usb_serials.add(device_key.split(":", 1)[1])
                    self._hub.stop_adb_direct_stream(device_key)
                if saved is not None:
                    self._status_bar.showMessage(f"Grabación guardada en {saved}", 5000)
                self._rebuild_cards()

            def _on_window_record_requested(self, device_key: str, fmt_str: str) -> None:
                win = self._windows.get(device_key)
                if device_key not in self._active_streams:
                    if win is not None:
                        win.show_status("Espera a que el dispositivo transmita")
                    return

                rec_fmt: RecordingFormat = "mkv" if fmt_str == "mkv" else "mp4"
                recording, path = self._hub.toggle_recording(device_key, format_override=rec_fmt)
                if win is not None:
                    win.set_recording(recording)
                    if recording and path is not None:
                        win.show_status(f"● Grabando: {path.name}", 2800)
                    elif path is not None:
                        win.show_status(f"Guardado: {path.name}", 3800)
                        self._status_bar.showMessage(f"Grabación guardada en {path}", 6000)
                    else:
                        win.show_status("Grabación cancelada (sin keyframe)")

            def _merged_devices(self) -> list[tuple[str, str, str, str, str]]:
                """(key, name, connection, address, status)"""
                merged: dict[str, tuple[str, str, str, str, str]] = {}

                for key, dev in self._discovered.items():
                    merged[key] = (key, dev.name, dev.connection, dev.address, dev.status)

                for key, info in self._active_streams.items():
                    conn = str(info.get("connection", "wifi"))
                    addr = str(info.get("address", ""))
                    name = str(info.get("name", key))

                    if conn == "usb":
                        matching_usb_keys = [
                            dk
                            for dk, drow in merged.items()
                            if dk != key
                            and dk.startswith("usb:")
                            and drow[4] == "ready"
                            and (drow[1].lower() in name.lower() or name.lower() in drow[1].lower())
                        ]
                        for dup_key in matching_usb_keys:
                            merged.pop(dup_key, None)

                    merged[key] = (key, name, conn, addr, "streaming")

                order = {"streaming": 0, "ready": 1, "unauthorized": 2, "offline": 3}
                return sorted(merged.values(), key=lambda row: (order.get(row[4], 9), row[1].lower()))

            def _rebuild_cards(self) -> None:
                while self._cards_layout.count():
                    item = self._cards_layout.takeAt(0)
                    w = item.widget()
                    if w is not None:
                        w.deleteLater()

                rows = self._merged_devices()
                if not rows:
                    empty = QFrame(self._cards_host)
                    empty.setStyleSheet(
                        f"QFrame {{ background-color: {BG_SURFACE}; border: 1px dashed {BORDER_SUBTLE}; border-radius: 10px; }}"
                    )
                    el = QVBoxLayout(empty)
                    el.setContentsMargins(16, 26, 16, 26)
                    lbl = QLabel(
                        f"<div style='color:{TEXT_PRIMARY}; font-weight:600; font-size:13px;'>Sin dispositivos detectados</div>"
                        f"<div style='color:{TEXT_SECONDARY}; font-size:11px; margin-top:6px;'>"
                        f"Conecta un teléfono por <b>USB</b> para verlo aquí y pulsar <b>▶ Ver</b>,<br>"
                        f"o abre <b>DragonGlass</b> en el teléfono para proyectar por <b>Wi-Fi</b>.</div>"
                    )
                    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    lbl.setWordWrap(True)
                    el.addWidget(lbl)
                    self._cards_layout.addWidget(empty)
                else:
                    for key, name, conn, addr, status in rows:
                        if status == "streaming":
                            sub = f"{'USB Directo' if conn == 'usb' else f'Wi-Fi • {addr}'}  ·  En vivo"
                        elif status == "ready":
                            sub = (
                                "USB  ·  Listo (sin abrir app)"
                                if conn == "usb"
                                else f"Wi-Fi • {addr}  ·  Listo"
                            )
                        elif status == "unauthorized":
                            sub = "USB  ·  Acepta depuración en tu teléfono"
                        else:
                            sub = "Desconectado"

                        card = DeviceCardWidget(
                            device_key=key,
                            name=name,
                            connection=conn,
                            subtitle=sub,
                            status=status,
                            is_open=(key in self._windows),
                        )
                        card.action_clicked.connect(self._on_card_action)
                        self._cards_layout.addWidget(card)

                self._cards_layout.addStretch(1)
                self._count_lbl.setText(f"{len(rows)} detectados · {len(self._windows)} abiertas")

            def _on_open_all_devices(self) -> None:
                self._dismissed_usb_serials.clear()
                for key, name, conn, addr, status in self._merged_devices():
                    if status not in ("streaming", "ready"):
                        continue
                    if key in self._windows:
                        continue
                    dev = self._discovered.get(key)
                    if dev is not None and conn == "usb" and dev.usb_serial and key not in self._active_streams:
                        self._hub.start_adb_direct_stream(dev.usb_serial, dev.name)
                    else:
                        badge = "USB" if conn == "usb" else f"Wi-Fi • {addr}"
                        self._open_or_focus_window(key, name, badge)
                self._rebuild_cards()

            def _on_close_all_windows(self) -> None:
                for key, win in list(self._windows.items()):
                    if key.startswith("usb:"):
                        self._dismissed_usb_serials.add(key.split(":", 1)[1])
                        self._hub.stop_adb_direct_stream(key)
                    win.close()
                self._windows.clear()
                self._rebuild_cards()

            def _on_format_changed(self, fmt: str) -> None:
                recording_fmt: RecordingFormat = "mkv" if fmt == "mkv" else "mp4"
                self._config.recording_format = recording_fmt
                self._hub.update_recording_defaults(self._config)
                for win in self._windows.values():
                    win.set_recording_format(recording_fmt)
                save_settings(self._config)

            def _on_open_settings(self) -> None:
                dialog = SettingsDialog(self._config, self)
                if dialog.exec() != QDialog.DialogCode.Accepted:
                    return

                new_cfg = dialog.build_config(self._config)
                saved_path = save_settings(new_cfg)
                self._config = new_cfg

                self._format_combo.blockSignals(True)
                self._format_combo.setCurrentText(new_cfg.recording_format)
                self._format_combo.blockSignals(False)
                self._auto_usb_toggle.blockSignals(True)
                self._auto_usb_toggle.setChecked(new_cfg.auto_project_usb)
                self._auto_usb_toggle.blockSignals(False)
                for win in self._windows.values():
                    win.set_recording_format(new_cfg.recording_format)

                self._refresh_pc_info()
                self._restart_services()
                self._status_bar.showMessage(f"Configuración guardada en {saved_path}", 4000)

            def _on_error(self, message: str) -> None:
                self._status_bar.showMessage(f"Error: {message}", 5000)

            def closeEvent(self, event: Any) -> None:  # noqa: N802
                self._shutting_down = True
                for win in list(self._windows.values()):
                    win.close()
                self._windows.clear()
                self._stop_services()
                self._hub.shutdown()
                super().closeEvent(event)

        set_windows_app_id("DragonGlass.App.1")
        app = QApplication.instance() or QApplication([])
        app.setApplicationName("DragonGlass")
        icon_file = asset_path("dragonglass.ico")
        if not icon_file.exists():
            icon_file = asset_path("dragonglass.png")
        if icon_file.exists():
            app.setWindowIcon(QIcon(str(icon_file)))
        app.setStyleSheet(APP_DARK_QSS)
        window = HubWindow()
        window.show()
        return int(app.exec())
