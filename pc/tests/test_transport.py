from __future__ import annotations

import json
import socket
import threading
import unittest

from screenglass.protocol import PacketType, encode_packet
from screenglass.transport import TcpServerTransport


class TcpServerTransportTests(unittest.TestCase):
    def test_receives_framed_packets_over_loopback(self) -> None:
        server = TcpServerTransport(host="127.0.0.1", port=0, accept_timeout_s=0.1)
        server.start()
        assert server._server_socket is not None
        bound_port = server._server_socket.getsockname()[1]

        received = []

        def run_server() -> None:
            for pkt in server.iter_packets():
                received.append(pkt)
                if pkt.packet_type == PacketType.STOP:
                    break

        thread = threading.Thread(target=run_server, daemon=True)
        thread.start()

        try:
            with socket.create_connection(("127.0.0.1", bound_port), timeout=2.0) as client:
                hello = json.dumps({"device": "TestPhone", "width": 1080, "height": 1920}).encode("utf-8")
                client.sendall(encode_packet(PacketType.HELLO, hello, timestamp_us=0))
                client.sendall(encode_packet(PacketType.VIDEO_CONFIG, b"\x00\x00\x00\x01\x67sps", timestamp_us=0))
                client.sendall(encode_packet(PacketType.VIDEO_KEYFRAME, b"\x00\x00\x00\x01\x65idr", timestamp_us=1000))
                client.sendall(encode_packet(PacketType.STOP, b"", timestamp_us=2000))

            thread.join(timeout=2.0)
            self.assertFalse(thread.is_alive())
            self.assertEqual(
                [p.packet_type for p in received],
                [
                    PacketType.HELLO,
                    PacketType.VIDEO_CONFIG,
                    PacketType.VIDEO_KEYFRAME,
                    PacketType.STOP,
                ],
            )
            self.assertEqual(received[0].decode_json()["device"], "TestPhone")
            self.assertEqual(received[2].timestamp_us, 1000)
        finally:
            server.close()


if __name__ == "__main__":
    unittest.main()

