from __future__ import annotations

import io
import json
import unittest

from screenglass.protocol import (
    HEADER_SIZE,
    PacketType,
    ProtocolError,
    decode_header,
    encode_packet,
    read_packet,
)


class ProtocolFramingTests(unittest.TestCase):
    def test_round_trip_hello_packet(self) -> None:
        metadata = {
            "device": "Pixel 8",
            "width": 1080,
            "height": 1920,
            "fps": 60,
            "codec": "h264",
            "mode": "wifi",
        }
        payload = json.dumps(metadata).encode("utf-8")
        raw = encode_packet(PacketType.HELLO, payload, timestamp_us=123456)

        self.assertEqual(len(raw), HEADER_SIZE + len(payload))
        parsed = read_packet(io.BytesIO(raw))
        self.assertEqual(parsed.packet_type, PacketType.HELLO)
        self.assertEqual(parsed.timestamp_us, 123456)
        self.assertEqual(parsed.decode_json(), metadata)

    def test_empty_stop_packet(self) -> None:
        raw = encode_packet(PacketType.STOP)
        parsed = read_packet(io.BytesIO(raw))
        self.assertEqual(parsed.packet_type, PacketType.STOP)
        self.assertEqual(parsed.payload, b"")
        self.assertEqual(parsed.timestamp_us, 0)

    def test_invalid_magic_raises_protocol_error(self) -> None:
        bad_header = b"XX" + bytes(HEADER_SIZE - 2)
        with self.assertRaises(ProtocolError):
            decode_header(bad_header)

    def test_unknown_packet_type_raises_protocol_error(self) -> None:
        bad_header = b"SG\x01\x99" + bytes(HEADER_SIZE - 4)
        with self.assertRaises(ProtocolError):
            decode_header(bad_header)


if __name__ == "__main__":
    unittest.main()

