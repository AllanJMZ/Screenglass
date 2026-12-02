from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class DecodedFrame:
    rgb: Any  # numpy.ndarray (H, W, 3), dtype=uint8
    width: int
    height: int
    pts_us: int


class VideoDecoder:
    """Decodifica unidades NAL H.264/H.265 en tiempo real usando PyAV."""

    def __init__(self, codec_name: str = "h264") -> None:
        self.codec_name = codec_name
        self._context: Any | None = None
        self._codec_config: bytes | None = None
        self._config_applied: bool = False

    def open(self) -> None:
        import av  # type: ignore[import-untyped]

        ctx = av.CodecContext.create(self.codec_name, "r")
        # SLICE evita el buffering multi-frame de frame-threading para mínima latencia en vivo
        ctx.thread_type = "SLICE"
        self._context = ctx

    def feed_codec_config(self, config_bytes: bytes) -> None:
        """Registra SPS/PPS (H.264) o VPS/SPS/PPS (H.265) para anteponerlos al siguiente keyframe."""
        self._codec_config = config_bytes
        self._config_applied = False
        if self._context is None:
            self.open()

    def decode(self, payload: bytes, pts_us: int = 0) -> list[DecodedFrame]:
        if not payload:
            return []
        if self._context is None:
            self.open()

        import av  # type: ignore[import-untyped]

        data = payload
        if self._codec_config and not self._config_applied:
            if not payload.startswith(self._codec_config):
                data = self._codec_config + payload
            self._config_applied = True

        packet = av.Packet(data)
        packet.pts = pts_us
        packet.dts = pts_us

        try:
            frames = self._context.decode(packet)
        except av.error.InvalidDataError:
            self._config_applied = False
            return []

        decoded: list[DecodedFrame] = []
        for frame in frames:
            rgb = frame.to_ndarray(format="rgb24")
            decoded.append(
                DecodedFrame(
                    rgb=rgb,
                    width=frame.width,
                    height=frame.height,
                    pts_us=frame.pts if frame.pts is not None else pts_us,
                )
            )
        return decoded

    def decode_stream_chunk(self, chunk: bytes, pts_us: int = 0) -> list[DecodedFrame]:
        """Decodifica un trozo arbitrario de flujo H.264 Annex-B usando el parser nativo de FFmpeg."""
        if not chunk:
            return []
        if self._context is None:
            self.open()

        import av  # type: ignore[import-untyped]

        decoded: list[DecodedFrame] = []
        for packet in self._context.parse(chunk):
            packet.pts = pts_us
            packet.dts = pts_us
            try:
                frames = self._context.decode(packet)
            except av.error.InvalidDataError:
                continue
            for frame in frames:
                rgb = frame.to_ndarray(format="rgb24")
                decoded.append(
                    DecodedFrame(
                        rgb=rgb,
                        width=frame.width,
                        height=frame.height,
                        pts_us=frame.pts if frame.pts is not None else pts_us,
                    )
                )
        return decoded

    def reset(self, codec_name: str | None = None) -> None:
        if codec_name:
            self.codec_name = codec_name
        self._context = None
        self._codec_config = None
        self._config_applied = False

    def close(self) -> None:
        self._context = None
