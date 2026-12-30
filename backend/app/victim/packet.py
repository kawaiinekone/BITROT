"""64-bit EchoBeacon victim response packet encoder/decoder.

Wire format (big-endian, 8 bytes = 64 bits):
    [16-bit sample_gap | 32-bit HMAC-SHA3-256 tag | 16-bit parity (CRC-16-CCITT)]
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from app.victim.authentication import compute_tag32, verify_tag32

PACKET_STRUCT = struct.Struct(">HIH")
PACKET_SIZE_BYTES: int = PACKET_STRUCT.size  # 8 bytes = 64 bits


class PacketError(ValueError):
    """Raised when a 64-bit victim packet fails length, parity, or format checks."""


def compute_parity16(sample_gap: int, auth_tag: int) -> int:
    """Compute deterministic 16-bit CRC-16-CCITT parity over (sample_gap, auth_tag)."""
    if not (0 <= sample_gap <= 0xFFFF):
        raise ValueError(f"sample_gap out of uint16 range: {sample_gap}")
    if not (0 <= auth_tag <= 0xFFFFFFFF):
        raise ValueError(f"auth_tag out of uint32 range: {auth_tag}")

    payload = struct.pack(">HI", sample_gap, auth_tag)
    crc = 0xFFFF
    for byte in payload:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class VictimPacket:
    sample_gap: int  # uint16 (exact victim turnaround dt_v in PCM samples)
    auth_tag: int    # uint32 (truncated HMAC-SHA3-256)
    parity: int      # uint16 (CRC-16-CCITT)

    @property
    def dt_v(self) -> int:
        """Alias for the 16-bit victim turnaround time `dt_v` (samples)."""
        return self.sample_gap

    @classmethod
    def build(
        cls,
        sample_gap: int,
        key: bytes,
        nonce: bytes = b"",
    ) -> VictimPacket:
        """Build a signed 64-bit packet using HMAC-SHA3-256 over sample_gap (+ optional nonce)."""
        if not (0 <= sample_gap <= 0xFFFF):
            raise ValueError(f"sample_gap out of uint16 range: {sample_gap}")
        message = struct.pack(">H", sample_gap) + bytes(nonce)
        tag = compute_tag32(key, message)
        parity = compute_parity16(sample_gap, tag)
        return cls(sample_gap=sample_gap, auth_tag=tag, parity=parity)

    def to_bytes(self) -> bytes:
        return PACKET_STRUCT.pack(self.sample_gap, self.auth_tag, self.parity)

    def to_int64(self) -> int:
        return int.from_bytes(self.to_bytes(), byteorder="big", signed=False)

    @classmethod
    def from_bytes(cls, data: bytes) -> VictimPacket:
        """Decode and parity-check an 8-byte (64-bit) victim packet."""
        if len(data) != PACKET_SIZE_BYTES:
            raise PacketError(
                f"Invalid packet length: expected {PACKET_SIZE_BYTES} bytes, got {len(data)}"
            )
        sample_gap, auth_tag, parity = PACKET_STRUCT.unpack(data)
        expected_parity = compute_parity16(sample_gap, auth_tag)
        if parity != expected_parity:
            raise PacketError(
                f"Parity mismatch: expected 0x{expected_parity:04X}, got 0x{parity:04X}"
            )
        return cls(sample_gap=sample_gap, auth_tag=auth_tag, parity=parity)

    @classmethod
    def from_int64(cls, value: int) -> VictimPacket:
        if not (0 <= value <= 0xFFFFFFFFFFFFFFFF):
            raise PacketError("Value out of uint64 range")
        return cls.from_bytes(value.to_bytes(PACKET_SIZE_BYTES, byteorder="big", signed=False))

    def verify_auth(self, key: bytes, nonce: bytes = b"") -> bool:
        message = struct.pack(">H", self.sample_gap) + bytes(nonce)
        return verify_tag32(key, message, self.auth_tag)
