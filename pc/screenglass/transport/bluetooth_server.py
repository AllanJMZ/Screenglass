from __future__ import annotations

from typing import Iterator

from screenglass.protocol import Packet

from .base import BaseServerTransport


class BluetoothServerTransport(BaseServerTransport):
    """Esqueleto de servidor Bluetooth RFCOMM (SPP) sobre sockets nativos de Windows."""

    def __init__(self, channel: int = 4) -> None:
        self.channel = channel

    def start(self) -> None:
        raise NotImplementedError("El servidor Bluetooth RFCOMM se implementará en la siguiente fase.")

    def iter_packets(self) -> Iterator[Packet]:
        raise NotImplementedError("El servidor Bluetooth RFCOMM se implementará en la siguiente fase.")

    def close(self) -> None:
        pass

