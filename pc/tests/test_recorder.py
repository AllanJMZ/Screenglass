from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from screenglass.media.recorder import VideoRecorder


class _FakePacket:
    def __init__(self, payload: bytes) -> None:
        self.payload = payload
        self.stream = None
        self.pts = None
        self.dts = None
        self.time_base = None
        self.is_keyframe = False


class _FakeStream:
    def __init__(self, codec_name: str, rate: int) -> None:
        self.codec_name = codec_name
        self.rate = rate
        self.width = 0
        self.height = 0
        self.pix_fmt = ""
        self.time_base = None
        self.codec_context = SimpleNamespace(extradata=None)


class _FakeContainer:
    def __init__(self, path: str, mode: str, options: dict[str, str]) -> None:
        self.path = Path(path)
        self.mode = mode
        self.options = options
        self.streams: list[_FakeStream] = []
        self.muxed: list[_FakePacket] = []
        self.closed = False
        self.path.write_bytes(b"")

    def add_stream(self, codec_name: str, rate: int) -> _FakeStream:
        stream = _FakeStream(codec_name, rate)
        self.streams.append(stream)
        return stream

    def mux(self, packet: _FakePacket) -> None:
        self.muxed.append(packet)

    def close(self) -> None:
        self.closed = True


class VideoRecorderTests(unittest.TestCase):
    def test_waits_for_keyframe_prepends_sps_and_uses_fragmented_mp4(self) -> None:
        created_containers: list[_FakeContainer] = []

        def fake_open(path: str, mode: str = "w", options: dict[str, str] | None = None) -> _FakeContainer:
            container = _FakeContainer(path, mode, options or {})
            created_containers.append(container)
            return container

        fake_av = SimpleNamespace(open=fake_open, Packet=_FakePacket)

        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(sys.modules, {"av": fake_av}):
            recorder = VideoRecorder(Path(tmpdir), recording_format="mp4")
            sps_pps = b"\x00\x00\x00\x01\x67SPS\x00\x00\x00\x01\x68PPS"
            recorder.update_codec_config(sps_pps)

            out_path = recorder.start(width=1080, height=1920, fps=60)
            self.assertEqual(out_path.suffix, ".mp4")
            self.assertEqual(
                created_containers[0].options.get("movflags"),
                "frag_keyframe+empty_moov+default_base_moof",
            )

            # Los P-frames antes del primer keyframe deben ignorarse
            self.assertFalse(recorder.write_encoded_packet(b"pframe0", pts_us=100, is_keyframe=False))
            self.assertTrue(recorder.waiting_for_keyframe)

            # El primer keyframe inicia en pts=0 y antepone SPS/PPS
            self.assertTrue(recorder.write_encoded_packet(b"idr1", pts_us=5000, is_keyframe=True))
            self.assertFalse(recorder.waiting_for_keyframe)
            self.assertTrue(recorder.write_encoded_packet(b"pframe2", pts_us=21667, is_keyframe=False))

            saved = recorder.stop()
            self.assertEqual(saved, out_path)
            self.assertTrue(created_containers[0].closed)

            muxed = created_containers[0].muxed
            self.assertEqual(len(muxed), 2)
            self.assertEqual(muxed[0].payload, sps_pps + b"idr1")
            self.assertEqual(muxed[0].pts, 0)
            self.assertTrue(muxed[0].is_keyframe)
            self.assertEqual(muxed[1].payload, b"pframe2")
            self.assertEqual(muxed[1].pts, 16667)

    def test_mkv_cleanup_when_stopped_without_keyframes(self) -> None:
        fake_av = SimpleNamespace(
            open=lambda path, mode="w", options=None: _FakeContainer(path, mode, options or {}),
            Packet=_FakePacket,
        )

        with tempfile.TemporaryDirectory() as tmpdir, patch.dict(sys.modules, {"av": fake_av}):
            recorder = VideoRecorder(Path(tmpdir), recording_format="mkv")
            out_path = recorder.start(width=1080, height=1920, fps=60)
            self.assertEqual(out_path.suffix, ".mkv")
            self.assertTrue(out_path.exists())

            saved = recorder.stop()
            self.assertIsNone(saved)
            self.assertFalse(out_path.exists())


if __name__ == "__main__":
    unittest.main()

