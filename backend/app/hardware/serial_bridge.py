"""Non-blocking UART parser for the 15-byte little-endian EchoBeacon FPGA frame.

Frame layout (15 bytes, little-endian):
    [0xAA | dt12:u32 | dt13:u32 | dt14:u32 | sha3_pass:u8 | 0x55]
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Optional

from app.config import (
    SERIAL_BAUDRATE,
    SERIAL_FOOTER,
    SERIAL_FRAME_SIZE,
    SERIAL_HEADER,
)

try:
    import serial
except ImportError:  # pragma: no cover - pyserial is installed in venv
    serial = None  # type: ignore[assignment]

FRAME_HEADER: int = SERIAL_HEADER
FRAME_FOOTER: int = SERIAL_FOOTER
FRAME_STRUCT = struct.Struct("<BIIIBB")
FRAME_SIZE: int = FRAME_STRUCT.size  # 15 bytes

assert FRAME_SIZE == SERIAL_FRAME_SIZE


@dataclass(frozen=True)
class SerialFrame:
    dt12: int
    dt13: int
    dt14: int
    sha3_pass: bool

    def to_bytes(self) -> bytes:
        return encode_frame(self.dt12, self.dt13, self.dt14, self.sha3_pass)


def encode_frame(dt12: int, dt13: int, dt14: int, sha3_pass: bool | int) -> bytes:
    """Encode a 15-byte little-endian serial frame."""
    pass_byte = 1 if sha3_pass else 0
    return FRAME_STRUCT.pack(
        FRAME_HEADER,
        int(dt12) & 0xFFFFFFFF,
        int(dt13) & 0xFFFFFFFF,
        int(dt14) & 0xFFFFFFFF,
        pass_byte,
        FRAME_FOOTER,
    )


class SerialStreamParser:
    """Stateful byte-stream parser with automatic header/footer resynchronization."""

    def __init__(self, max_buffer_bytes: int = 4096) -> None:
        self._buf = bytearray()
        self._max_buffer_bytes = max_buffer_bytes
        self.dropped_bytes: int = 0
        self.frames_parsed: int = 0

    def reset(self) -> None:
        self._buf.clear()

    @property
    def buffered_bytes(self) -> int:
        return len(self._buf)

    def feed(self, data: bytes | bytearray) -> list[SerialFrame]:
        """Feed raw bytes into the stream buffer and return all valid parsed frames."""
        if not data:
            return []

        self._buf.extend(data)
        if len(self._buf) > self._max_buffer_bytes:
            overflow = len(self._buf) - self._max_buffer_bytes
            del self._buf[:overflow]
            self.dropped_bytes += overflow

        frames: list[SerialFrame] = []
        while len(self._buf) >= FRAME_SIZE:
            header_idx = self._buf.find(FRAME_HEADER)
            if header_idx == -1:
                self.dropped_bytes += len(self._buf)
                self._buf.clear()
                break
            if header_idx > 0:
                del self._buf[:header_idx]
                self.dropped_bytes += header_idx
            if len(self._buf) < FRAME_SIZE:
                break

            if self._buf[FRAME_SIZE - 1] != FRAME_FOOTER:
                # False 0xAA sync byte: advance by 1 byte and resync
                del self._buf[0]
                self.dropped_bytes += 1
                continue

            raw = bytes(self._buf[:FRAME_SIZE])
            del self._buf[:FRAME_SIZE]
            header, dt12, dt13, dt14, sha3_byte, footer = FRAME_STRUCT.unpack(raw)
            if header == FRAME_HEADER and footer == FRAME_FOOTER:
                frames.append(
                    SerialFrame(
                        dt12=dt12,
                        dt13=dt13,
                        dt14=dt14,
                        sha3_pass=bool(sha3_byte),
                    )
                )
                self.frames_parsed += 1

        return frames


class SerialBridge:
    """Non-blocking pyserial wrapper at 921600 baud using SerialStreamParser."""

    def __init__(
        self,
        port: Optional[str] = None,
        baudrate: int = SERIAL_BAUDRATE,
    ) -> None:
        self.port = port
        self.baudrate = baudrate
        self.parser = SerialStreamParser()
        self._serial = None

    @property
    def is_open(self) -> bool:
        return bool(self._serial is not None and getattr(self._serial, "is_open", False))

    def open(self) -> bool:
        if self.port is None or serial is None:
            return False
        try:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=0.0,        # non-blocking read
                write_timeout=0.0,  # non-blocking write
            )
            return True
        except Exception:
            self._serial = None
            return False

    def close(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            except Exception:
                pass
            self._serial = None

    def poll(self, max_bytes: int = 1024) -> list[SerialFrame]:
        """Perform a non-blocking read and return any complete frames parsed."""
        if not self.is_open:
            return []
        try:
            waiting = getattr(self._serial, "in_waiting", 0)
            to_read = min(max_bytes, waiting) if waiting else max_bytes
            chunk = self._serial.read(to_read)
        except Exception:
            return []
        if not chunk:
            return []
        return self.parser.feed(chunk)
