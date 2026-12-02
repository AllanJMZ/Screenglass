from __future__ import annotations

import json
import socket
import threading
import time
import unittest

from screenglass.discovery import WifiDiscoveryListener, parse_wifi_beacon
from screenglass.protocol import Packet, PacketType, encode_packet, read_packet
from screenglass.transport import MultiClientTcpServer, parse_adb_devices_output


class DiscoveryAndMultiClientTests(unittest.TestCase):
    def test_parse_adb_devices_output(self) -> None:
        sample = (
            "List of devices attached\n"
            "R5CT12345AB    device product:e1qxxx model:SM_S921B device:e1q transport_id:2\n"
            "emulator-5554  unauthorized transport_id:3\n"
            "ZY22446688     offline\n"
        )
        devices = parse_adb_devices_output(sample)
        self.assertEqual(len(devices), 3)
        self.assertEqual(devices[0].serial, "R5CT12345AB")
        self.assertEqual(devices[0].state, "device")
        self.assertEqual(devices[0].display_name, "SM S921B")
        self.assertEqual(devices[1].state, "unauthorized")
        self.assertEqual(devices[2].state, "offline")

    def test_parse_wifi_beacon_valid_and_invalid(self) -> None:
        raw = json.dumps(
            {
                "app": "screenglass",
                "version": 1,
                "device_id": "abc-123",
                "name": "Xiaomi 13T",
                "streaming": False,
                "port": 27183,
            }
        ).encode("utf-8")
        dev = parse_wifi_beacon(raw, "192.168.1.77", now=10.0)
        self.assertIsNotNone(dev)
        assert dev is not None
        self.assertEqual(dev.key, "wifi:abc-123")
        self.assertEqual(dev.name, "Xiaomi 13T")
        self.assertEqual(dev.address, "192.168.1.77")
        self.assertEqual(dev.status, "ready")

        self.assertIsNone(parse_wifi_beacon(b'{"app": "other"}', "192.168.1.77"))
        self.assertIsNone(parse_wifi_beacon(b"not-json", "192.168.1.77"))

    def test_wifi_discovery_listener_receives_udp_beacon(self) -> None:
        listener = WifiDiscoveryListener(port=0, ttl_s=5.0)
        listener.start()
        try:
            assert listener._socket is not None
            port = listener._socket.getsockname()[1]

            payload = json.dumps(
                {
                    "app": "screenglass",
                    "version": 1,
                    "device_id": "phone-udp-1",
                    "name": "Pixel 9",
                    "streaming": True,
                }
            ).encode("utf-8")

            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                sender.sendto(payload, ("127.0.0.1", port))

            deadline = time.monotonic() + 2.0
            found = []
            while time.monotonic() < deadline:
                found = listener.snapshot()
                if found:
                    break
                time.sleep(0.05)

            self.assertEqual(len(found), 1)
            self.assertEqual(found[0].name, "Pixel 9")
            self.assertEqual(found[0].status, "streaming")
        finally:
            listener.stop()

    def test_multi_client_tcp_server_handles_two_phones_simultaneously(self) -> None:
        server = MultiClientTcpServer(host="127.0.0.1", port=0, accept_timeout_s=0.1)
        received_names: list[str] = []
        disconnected: list[str] = []
        done_event = threading.Event()
        lock = threading.Lock()

        def on_connect(_sid: str, _ip: str) -> None:
            pass

        def on_packet(_sid: str, packet: Packet) -> None:
            if packet.packet_type == PacketType.HELLO:
                with lock:
                    received_names.append(packet.decode_json()["device"])

        def on_disconnect(sid: str) -> None:
            with lock:
                disconnected.append(sid)
                if len(disconnected) == 2:
                    done_event.set()

        server.start(on_connect=on_connect, on_packet=on_packet, on_disconnect=on_disconnect)
        try:
            port = server.bound_port

            def run_phone(name: str) -> None:
                with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
                    hello = json.dumps({"device": name, "device_id": name.lower()}).encode("utf-8")
                    sock.sendall(encode_packet(PacketType.HELLO, hello))
                    sock.sendall(encode_packet(PacketType.STOP))

            t1 = threading.Thread(target=run_phone, args=("PhoneA",))
            t2 = threading.Thread(target=run_phone, args=("PhoneB",))
            t1.start()
            t2.start()
            t1.join(timeout=2.0)
            t2.join(timeout=2.0)

            self.assertTrue(done_event.wait(timeout=2.0))
            self.assertCountEqual(received_names, ["PhoneA", "PhoneB"])
        finally:
            server.stop()

    def test_multi_client_tcp_server_sends_bidirectional_control_packet(self) -> None:
        server = MultiClientTcpServer(host="127.0.0.1", port=0, accept_timeout_s=0.1)
        connected_sid: list[str] = []
        ready = threading.Event()

        def on_connect(sid: str, _ip: str) -> None:
            connected_sid.append(sid)
            ready.set()

        server.start(on_connect=on_connect, on_packet=lambda _s, _p: None, on_disconnect=lambda _s: None)
        try:
            with socket.create_connection(("127.0.0.1", server.bound_port), timeout=2.0) as sock:
                self.assertTrue(ready.wait(timeout=2.0))
                cmd = {"cmd": "tap", "x": 0.42, "y": 0.73}
                sent = server.send_packet(connected_sid[0], PacketType.CONTROL, json.dumps(cmd).encode("utf-8"))
                self.assertTrue(sent)

                with sock.makefile("rb") as stream:
                    received = read_packet(stream)
                self.assertEqual(received.packet_type, PacketType.CONTROL)
                self.assertEqual(received.decode_json(), cmd)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()

