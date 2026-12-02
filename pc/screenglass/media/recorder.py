from __future__ import annotations

from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

from screenglass.config import RecordingFormat

TIME_BASE_US = Fraction(1, 1_000_000)


class VideoRecorder:
    """
    Graba el flujo H.264/H.265 recibido haciendo remux directo sin recodificar (0% CPU extra).

    - Por defecto usa MP4 fragmentado (`frag_keyframe+empty_moov+default_base_moof`):
      compatible con Windows y resistente a desconexiones inesperadas.
    - También soporta MKV (`recording_format="mkv"`).
    - Espera automáticamente al primer keyframe (IDR) tras iniciar la grabación para evitar
      fotogramas corruptos al principio del video.
    """

    def __init__(
        self,
        output_dir: Path,
        recording_format: RecordingFormat = "mp4",
    ) -> None:
        self.output_dir = output_dir
        self.recording_format: RecordingFormat = recording_format

        self._codec_config: bytes | None = None
        self._container: Any | None = None
        self._stream: Any | None = None
        self._active: bool = False
        self._waiting_for_keyframe: bool = False
        self._base_pts_us: int | None = None
        self._last_pts_us: int = -1
        self._frames_written: int = 0
        self.current_file: Path | None = None

    @property
    def is_recording(self) -> bool:
        return self._active

    @property
    def waiting_for_keyframe(self) -> bool:
        return self._active and self._waiting_for_keyframe

    @property
    def frames_written(self) -> int:
        return self._frames_written

    def update_codec_config(self, config_bytes: bytes) -> None:
        """Guarda los últimos SPS/PPS para iniciar grabaciones en cualquier momento del stream."""
        if config_bytes:
            self._codec_config = config_bytes

    def start(
        self,
        width: int,
        height: int,
        fps: int = 60,
        codec_name: str = "h264",
        device_tag: str = "",
    ) -> Path:
        if self._active:
            assert self.current_file is not None
            return self.current_file

        import av  # type: ignore[import-untyped]

        self.output_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        ext = "mkv" if self.recording_format == "mkv" else "mp4"
        safe_tag = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in device_tag.strip())[:24].strip("_")
        prefix = f"dragonglass_{safe_tag}_{stamp}" if safe_tag else f"dragonglass_{stamp}"
        output_path = self.output_dir / f"{prefix}.{ext}"

        container_options: dict[str, str] = {}
        if ext == "mp4":
            container_options["movflags"] = "frag_keyframe+empty_moov+default_base_moof"

        container = av.open(str(output_path), mode="w", options=container_options)
        stream = container.add_stream(codec_name, rate=max(1, fps))
        stream.width = width
        stream.height = height
        stream.pix_fmt = "yuv420p"
        stream.time_base = TIME_BASE_US
        if self._codec_config:
            stream.codec_context.extradata = self._codec_config

        self._container = container
        self._stream = stream
        self._active = True
        self._waiting_for_keyframe = True
        self._base_pts_us = None
        self._last_pts_us = -1
        self._frames_written = 0
        self.current_file = output_path
        return output_path

    def write_encoded_packet(
        self,
        payload: bytes,
        pts_us: int,
        is_keyframe: bool,
    ) -> bool:
        """Escribe un paquete H.264/H.265 directamente en el contenedor. Devuelve True si se escribió."""
        if not self._active or self._container is None or self._stream is None or not payload:
            return False

        if self._waiting_for_keyframe:
            if not is_keyframe:
                return False
            self._waiting_for_keyframe = False
            self._base_pts_us = pts_us
            if self._codec_config and not payload.startswith(self._codec_config):
                payload = self._codec_config + payload

        import av  # type: ignore[import-untyped]

        rel_pts = max(0, pts_us - (self._base_pts_us or 0))
        if rel_pts <= self._last_pts_us:
            rel_pts = self._last_pts_us + 1
        self._last_pts_us = rel_pts

        packet = av.Packet(payload)
        packet.stream = self._stream
        packet.pts = rel_pts
        packet.dts = rel_pts
        packet.time_base = TIME_BASE_US
        packet.is_keyframe = is_keyframe

        self._container.mux(packet)
        self._frames_written += 1
        return True

    def stop(self) -> Path | None:
        if not self._active:
            return None

        finished = self.current_file
        frames_written = self._frames_written

        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass

        self._container = None
        self._stream = None
        self._active = False
        self._waiting_for_keyframe = False
        self._base_pts_us = None
        self._last_pts_us = -1
        self._frames_written = 0
        self.current_file = None

        # Si se detuvo antes de recibir un keyframe válido, limpiar el archivo vacío
        if finished is not None and frames_written == 0 and finished.exists():
            try:
                finished.unlink()
            except OSError:
                pass
            return None

        return finished
