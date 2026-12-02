from __future__ import annotations

import itertools
import socket
import threading
from typing import Callable, Iterator

from screenglass.protocol import Packet, PacketType, ProtocolError, encode_packet, read_packet

from .base import BaseServerTransport


class TcpServerTransport(BaseServerTransport):
    """Servidor TCP de cliente único (CLI headless y pruebas básicas)."""

    def __init__(self, host: str = "0.0.0.0", port: int = 27183, accept_timeout_s: float = 0.5) -> None:
        self.host = host
        self.port = port
        self.accept_timeout_s = accept_timeout_s
        self._server_socket: socket.socket | None = None
        self._client_socket: socket.socket | None = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        self._stop_event.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(1)
        srv.settimeout(self.accept_timeout_s)
        self._server_socket = srv

    def iter_packets(self) -> Iterator[Packet]:
        if self._server_socket is None:
            raise RuntimeError("Call start() before iter_packets()")

        client: socket.socket | None = None
        while not self._stop_event.is_set():
            try:
                client, _addr = self._server_socket.accept()
                break
            except TimeoutError:
                continue
            except OSError:
                return

        if client is None:
            return

        client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        client.settimeout(None)
        self._client_socket = client

        try:
            with client.makefile("rb") as stream:
                while not self._stop_event.is_set():
                    try:
                        yield read_packet(stream)
                    except (EOFError, OSError):
                        break
        finally:
            try:
                client.close()
            except OSError:
                pass
            if self._client_socket is client:
                self._client_socket = None

    def close(self) -> None:
        self._stop_event.set()
        for sock in (self._client_socket, self._server_socket):
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        self._client_socket = None
        self._server_socket = None


class MultiClientTcpServer:
    """
    Servidor TCP concurrente que acepta múltiples teléfonos Android a la vez
    (tanto por Wi-Fi como tunelizados por USB vía `adb reverse`).
    """

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 27183,
        accept_timeout_s: float = 0.4,
    ) -> None:
        self.host = host
        self.port = port
        self.accept_timeout_s = accept_timeout_s

        self._server_socket: socket.socket | None = None
        self._clients_lock = threading.Lock()
        self._clients: dict[str, socket.socket] = {}
        self._write_locks: dict[str, threading.Lock] = {}
        self._stop_event = threading.Event()
        self._accept_thread: threading.Thread | None = None
        self._id_counter = itertools.count(1)

    @property
    def bound_port(self) -> int:
        if self._server_socket is None:
            return self.port
        return int(self._server_socket.getsockname()[1])

    def start(
        self,
        on_connect: Callable[[str, str], None],
        on_packet: Callable[[str, Packet], None],
        on_disconnect: Callable[[str], None],
        on_error: Callable[[str, Exception], None] | None = None,
    ) -> None:
        self._stop_event.clear()
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((self.host, self.port))
        srv.listen(16)
        srv.settimeout(self.accept_timeout_s)
        self._server_socket = srv

        self._accept_thread = threading.Thread(
            target=self._accept_loop,
            args=(on_connect, on_packet, on_disconnect, on_error),
            name="Screenglass-TcpAccept",
            daemon=True,
        )
        self._accept_thread.start()

    def _accept_loop(
        self,
        on_connect: Callable[[str, str], None],
        on_packet: Callable[[str, Packet], None],
        on_disconnect: Callable[[str], None],
        on_error: Callable[[str, Exception], None] | None,
    ) -> None:
        srv = self._server_socket
        if srv is None:
            return

        while not self._stop_event.is_set():
            try:
                client, addr = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                break

            session_id = f"s{next(self._id_counter)}"
            peer_ip = str(addr[0])
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            client.settimeout(None)

            with self._clients_lock:
                self._clients[session_id] = client
                self._write_locks[session_id] = threading.Lock()

            thread = threading.Thread(
                target=self._client_loop,
                args=(session_id, peer_ip, client, on_connect, on_packet, on_disconnect, on_error),
                name=f"Screenglass-Client-{session_id}",
                daemon=True,
            )
            thread.start()

    def _client_loop(
        self,
        session_id: str,
        peer_ip: str,
        client: socket.socket,
        on_connect: Callable[[str, str], None],
        on_packet: Callable[[str, Packet], None],
        on_disconnect: Callable[[str], None],
        on_error: Callable[[str, Exception], None] | None,
    ) -> None:
        try:
            on_connect(session_id, peer_ip)
            with client.makefile("rb") as stream:
                while not self._stop_event.is_set():
                    try:
                        packet = read_packet(stream)
                    except (EOFError, OSError):
                        break
                    except ProtocolError as exc:
                        if on_error is not None:
                            on_error(session_id, exc)
                        break
                    on_packet(session_id, packet)
        except Exception as exc:
            if not self._stop_event.is_set() and on_error is not None:
                on_error(session_id, exc)
        finally:
            with self._clients_lock:
                self._clients.pop(session_id, None)
                self._write_locks.pop(session_id, None)
            try:
                client.close()
            except OSError:
                pass
            on_disconnect(session_id)

    def send_packet(self, session_id: str, packet_type: PacketType, payload: bytes = b"") -> bool:
        with self._clients_lock:
            client = self._clients.get(session_id)
            write_lock = self._write_locks.get(session_id)
        if client is None or write_lock is None:
            return False

        raw = encode_packet(packet_type, payload)
        with write_lock:
            try:
                client.sendall(raw)
                return True
            except OSError:
                return False

    def stop(self) -> None:
        self._stop_event.set()
        if self._server_socket is not None:
            try:
                self._server_socket.close()
            except OSError:
                pass
            self._server_socket = None

        with self._clients_lock:
            sockets = list(self._clients.values())
            self._clients.clear()
            self._write_locks.clear()

        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

        if self._accept_thread is not None:
            self._accept_thread.join(timeout=1.5)
            self._accept_thread = None
