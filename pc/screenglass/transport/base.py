from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Iterator

from screenglass.protocol import Packet


class BaseServerTransport(ABC):
    """Interfaz común para servidores receptores (TCP, USB vía ADB, Bluetooth)."""

    @abstractmethod
    def start(self) -> None:
        """Abre el canal de escucha."""

    @abstractmethod
    def iter_packets(self) -> Iterator[Packet]:
        """Acepta una conexión entrante y produce paquetes decodificados."""

    @abstractmethod
    def close(self) -> None:
        """Cierra sockets y libera recursos."""

