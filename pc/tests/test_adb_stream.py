from __future__ import annotations

import unittest

from screenglass.protocol import PacketType
from screenglass.transport import AnnexBSplitter, classify_nal_unit


class AnnexBSplitterTests(unittest.TestCase):
    def test_splits_sps_pps_idr_and_slice_across_arbitrary_chunks(self) -> None:
        sps = b"\x00\x00\x00\x01\x67\x42\x00\x1f"
        pps = b"\x00\x00\x00\x01\x68\xce\x3c\x80"
        idr = b"\x00\x00\x00\x01\x65\x88\x84\x21\xaa"
        pframe = b"\x00\x00\x00\x01\x41\x9a\x02\x33"
        stream = sps + pps + idr + pframe

        splitter = AnnexBSplitter()
        emitted = []
        # Alimentar en trozos pequeños de 5 bytes para probar fronteras partidas
        for i in range(0, len(stream), 5):
            emitted.extend(splitter.feed(stream[i : i + 5]))
        emitted.extend(splitter.flush())

        self.assertEqual(
            [ptype for ptype, _ in emitted],
            [PacketType.VIDEO_CONFIG, PacketType.VIDEO_KEYFRAME, PacketType.VIDEO_FRAME],
        )
        self.assertEqual(emitted[0][1], sps + pps)
        self.assertEqual(emitted[1][1], idr)
        self.assertEqual(emitted[2][1], pframe)

    def test_classify_nal_unit_handles_3_and_4_byte_start_codes(self) -> None:
        self.assertEqual(classify_nal_unit(b"\x00\x00\x01\x67abc"), PacketType.VIDEO_CONFIG)
        self.assertEqual(classify_nal_unit(b"\x00\x00\x00\x01\x65xyz"), PacketType.VIDEO_KEYFRAME)
        self.assertEqual(classify_nal_unit(b"\x00\x00\x01\x41xyz"), PacketType.VIDEO_FRAME)
        self.assertIsNone(classify_nal_unit(b"\x00\x00\x01\x06sei"))


if __name__ == "__main__":
    unittest.main()

