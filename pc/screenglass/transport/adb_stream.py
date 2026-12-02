from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import threading
from typing import Callable

from screenglass.protocol import PacketType

START_CODE_4 = b"\x00\x00\x00\x01"
START_CODE_3 = b"\x00\x00\x01"
REMOTE_SERVER_PATH = "/data/local/tmp/dragonglass-server.jar"
SERVER_MAIN_CLASS = "com.screenglass.app.shell.UsbMirrorServer"


def _find_start_code(buf: bytearray, start: int) -> tuple[int, int]:
    idx3 = buf.find(START_CODE_3, start)
    if idx3 == -1:
        return -1, 0
    if idx3 > start and buf[idx3 - 1] == 0:
        return idx3 - 1, 4
    return idx3, 3


def classify_nal_unit(nal_with_start_code: bytes) -> PacketType | None:
    if nal_with_start_code.startswith(START_CODE_4):
        offset = 4
    elif nal_with_start_code.startswith(START_CODE_3):
        offset = 3
    else:
        return None
    if len(nal_with_start_code) <= offset:
        return None

    nal_type = nal_with_start_code[offset] & 0x1F
    if nal_type in (7, 8):
        return PacketType.VIDEO_CONFIG
    if nal_type == 5:
        return PacketType.VIDEO_KEYFRAME
    if nal_type in (1, 2, 3, 4):
        return PacketType.VIDEO_FRAME
    return None


class AnnexBSplitter:
    """Fragmenta un flujo H.264 Annex-B en unidades NAL clasificadas."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._pending_config = bytearray()

    def feed(self, chunk: bytes) -> list[tuple[PacketType, bytes]]:
        if not chunk:
            return []
        self._buffer.extend(chunk)
        emitted: list[tuple[PacketType, bytes]] = []

        first_pos, _ = _find_start_code(self._buffer, 0)
        if first_pos == -1:
            if len(self._buffer) > 4:
                del self._buffer[:-3]
            return emitted
        if first_pos > 0:
            del self._buffer[:first_pos]

        cursor = 0
        while True:
            _, sc_len = _find_start_code(self._buffer, cursor)
            next_pos, _ = _find_start_code(self._buffer, cursor + sc_len)
            if next_pos == -1:
                break

            nal = bytes(self._buffer[cursor:next_pos])
            cursor = next_pos
            self._handle_nal(nal, emitted)

        if cursor > 0:
            del self._buffer[:cursor]

        return emitted

    def flush(self) -> list[tuple[PacketType, bytes]]:
        emitted: list[tuple[PacketType, bytes]] = []
        if self._buffer:
            self._handle_nal(bytes(self._buffer), emitted)
            self._buffer.clear()
        if self._pending_config:
            emitted.append((PacketType.VIDEO_CONFIG, bytes(self._pending_config)))
            self._pending_config.clear()
        return emitted

    def _handle_nal(self, nal: bytes, out: list[tuple[PacketType, bytes]]) -> None:
        ptype = classify_nal_unit(nal)
        if ptype is None:
            return
        if ptype == PacketType.VIDEO_CONFIG:
            self._pending_config.extend(nal)
            return

        if self._pending_config:
            out.append((PacketType.VIDEO_CONFIG, bytes(self._pending_config)))
            self._pending_config.clear()
        out.append((ptype, nal))


class AdbAppProcessRunner:
    """
    Lanza nuestro motor propio Kotlin (`UsbMirrorServer`) en el teléfono vía `app_process`
    (como Vysor/scrcpy, sin `screenrecord` y sin abrir ninguna ventana en el teléfono).

    1. Sube `dragonglass-server.jar` (~690 KB) a `/data/local/tmp/`.
    2. Configura `adb -s <serial> reverse tcp:<port> tcp:<port>`.
    3. Ejecuta `app_process / com.screenglass.app.shell.UsbMirrorServer`, que se conecta
       directamente al `MultiClientTcpServer` de DragonGlass PC (60 FPS H.264 + touch < 5 ms).
    """

    def __init__(
        self,
        serial: str,
        port: int,
        server_jar: Path,
        adb_executable: str = "adb",
        max_size: int = 1080,
        bitrate_bps: int = 8_000_000,
        fps: int = 60,
    ) -> None:
        self.serial = serial
        self.port = port
        self.server_jar = server_jar
        self.adb_executable = adb_executable
        self.max_size = max_size
        self.bitrate_bps = bitrate_bps
        self.fps = fps

        self._stop_event = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None

    def start(
        self,
        on_ended: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            args=(on_ended, on_error),
            name=f"DragonGlass-UsbServer-{self.serial}",
            daemon=True,
        )
        self._thread.start()

    def _creationflags(self) -> int:
        if sys.platform == "win32":
            return getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return 0

    def _run_adb(self, args: list[str], timeout_s: float = 10.0) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.adb_executable, "-s", self.serial, *args],
            capture_output=True,
            text=True,
            timeout=timeout_s,
            creationflags=self._creationflags(),
            check=False,
        )

    def _run(
        self,
        on_ended: Callable[[], None],
        on_error: Callable[[str], None] | None,
    ) -> None:
        try:
            if not self.server_jar.exists():
                if on_error is not None:
                    on_error(f"No se encontró el motor USB: {self.server_jar.name}")
                return

            # 1. Subir dragonglass-server.jar al teléfono
            push = self._run_adb(["push", str(self.server_jar), REMOTE_SERVER_PATH], timeout_s=15.0)
            if push.returncode != 0:
                if on_error is not None:
                    on_error(f"Error al subir motor USB: {(push.stderr or push.stdout).strip()}")
                return

            if self._stop_event.is_set():
                return

            # 2. Asegurar túnel TCP inverso hacia DragonGlass PC
            rev = self._run_adb(["reverse", f"tcp:{self.port}", f"tcp:{self.port}"], timeout_s=6.0)
            if rev.returncode != 0:
                if on_error is not None:
                    on_error(f"Error en adb reverse: {(rev.stderr or rev.stdout).strip()}")
                return

            if self._stop_event.is_set():
                return

            # 3. Ejecutar UsbMirrorServer por app_process
            remote_cmd = (
                f"CLASSPATH={REMOTE_SERVER_PATH} app_process / {SERVER_MAIN_CLASS} "
                f"--port {self.port} --max-size {self.max_size} "
                f"--bitrate {self.bitrate_bps} --fps {self.fps} --serial {self.serial}"
            )
            proc = subprocess.Popen(
                [self.adb_executable, "-s", self.serial, "shell", remote_cmd],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                creationflags=self._creationflags(),
            )
            self._proc = proc
            out, err = proc.communicate()

            if not self._stop_event.is_set() and proc.returncode not in (0, None):
                detail = (err or out or "").strip()
                if detail and on_error is not None:
                    on_error(f"Motor USB detenido: {detail.splitlines()[-1][:140]}")
        except Exception as exc:
            if not self._stop_event.is_set() and on_error is not None:
                on_error(f"Error en motor USB: {exc}")
        finally:
            self._proc = None
            on_ended()

    def stop(self) -> None:
        self._stop_event.set()
        proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2.0)
        self._thread = None


# Alias de compatibilidad si alguna importación previa referenciaba el nombre anterior
AdbUsbStreamRunner = AdbAppProcessRunner
