"""Victim-side authentication, 64-bit packet framing, and duty-cycled responder."""

from app.victim.authentication import compute_hmac_sha3_256, compute_tag32, verify_tag32
from app.victim.packet import PACKET_SIZE_BYTES, PacketError, VictimPacket, compute_parity16
from app.victim.responder import ResponderState, VictimResponder

__all__ = [
    "compute_hmac_sha3_256",
    "compute_tag32",
    "verify_tag32",
    "PACKET_SIZE_BYTES",
    "PacketError",
    "VictimPacket",
    "compute_parity16",
    "ResponderState",
    "VictimResponder",
]
