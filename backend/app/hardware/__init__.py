"""Hardware interfaces: UART serial bridge and TDOA bearing solver."""

from app.hardware.bearing import solve_bearing_deg
from app.hardware.serial_bridge import (
    FRAME_FOOTER,
    FRAME_HEADER,
    FRAME_SIZE,
    SerialBridge,
    SerialFrame,
    SerialStreamParser,
    encode_frame,
)

__all__ = [
    "FRAME_HEADER",
    "FRAME_FOOTER",
    "FRAME_SIZE",
    "SerialFrame",
    "SerialStreamParser",
    "SerialBridge",
    "encode_frame",
    "solve_bearing_deg",
]
