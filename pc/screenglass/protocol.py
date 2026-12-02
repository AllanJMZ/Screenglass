from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
import json
import struct
from typing import Any, BinaryIO

PROTOCOL_MAGIC = b"SG"
PROTOCOL_VERSION = 1
HEADER_STRUCT = struct.Struct(">2sBBIQ")
HEADER_SIZE = HEADER_STRUCT.size  # 16 bytes
MAX_PAYLOAD_BYTES = 32 * 1024 * 1024  # 32 MiB safety cap


class ProtocolError(ValueError):
    """Raised when an incoming packet violates the Screenglass v1 framing spec."""


class PacketType(IntEnum):
    HELLO = 0x01
    VIDEO_CONFIG = 0x02
    VIDEO_FRAME = 0x03
    VIDEO_KEYFRAME = 0x04
    PING = 0x05
    STOP = 0x06
    CONTROL = 0x07


@dataclass(frozen=True, slots=True)
class Packet:
    packet_type: PacketType
    payload: bytes
    timestamp_us: int = 0

    def decode_json(self) -> dict[str, Any]:
        return json.loads(self.payload.decode("utf-8"))


def encode_packet(
    packet_type: PacketType,
    payload: bytes = b"",
    timestamp_us: int = 0,
) -> bytes:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ProtocolError(f"Payload exceeds maximum allowed size ({len(payload)} bytes)")
    header = HEADER_STRUCT.pack(
        PROTOCOL_MAGIC,
        PROTOCOL_VERSION,
        int(packet_type),
        len(payload),
        timestamp_us,
    )
    return header + payload


def decode_header(raw_header: bytes) -> tuple[PacketType, int, int]:
    if len(raw_header) != HEADER_SIZE:
        raise ProtocolError(f"Expected {HEADER_SIZE}-byte header, got {len(raw_header)} bytes")

    magic, version, raw_type, payload_length, timestamp_us = HEADER_STRUCT.unpack(raw_header)
    if magic != PROTOCOL_MAGIC:
        raise ProtocolError(f"Invalid magic bytes: {magic!r}")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"Unsupported protocol version: {version}")

    try:
        packet_type = PacketType(raw_type)
    except ValueError as exc:
        raise ProtocolError(f"Unknown packet type: 0x{raw_type:02x}") from exc

    if payload_length > MAX_PAYLOAD_BYTES:
        raise ProtocolError(f"Payload length {payload_length} exceeds limit")

    return packet_type, payload_length, timestamp_us


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            raise EOFError(f"Stream ended with {remaining} bytes remaining")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_packet(stream: BinaryIO) -> Packet:
    raw_header = _read_exact(stream, HEADER_SIZE)
    packet_type, payload_length, timestamp_us = decode_header(raw_header)
    payload = _read_exact(stream, payload_length) if payload_length > 0 else b""
    return Packet(packet_type=packet_type, payload=payload, timestamp_us=timestamp_us)

