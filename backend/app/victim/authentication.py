"""Genuine HMAC-SHA3-256 reference implementation truncated to 32 bits."""

from __future__ import annotations

import hashlib
import hmac


def compute_hmac_sha3_256(key: bytes, message: bytes) -> bytes:
    """Compute the full 32-byte HMAC-SHA3-256 digest."""
    if not isinstance(key, (bytes, bytearray)):
        raise TypeError("key must be bytes-like")
    if not isinstance(message, (bytes, bytearray)):
        raise TypeError("message must be bytes-like")
    return hmac.new(bytes(key), bytes(message), hashlib.sha3_256).digest()


def compute_tag32(key: bytes, message: bytes) -> int:
    """Compute HMAC-SHA3-256 and truncate to the most-significant 32 bits (uint32)."""
    digest = compute_hmac_sha3_256(key, message)
    return int.from_bytes(digest[:4], byteorder="big", signed=False)


def verify_tag32(key: bytes, message: bytes, tag32: int) -> bool:
    """Constant-time verification of a 32-bit truncated HMAC-SHA3-256 tag."""
    if not (0 <= tag32 <= 0xFFFFFFFF):
        return False
    expected = compute_tag32(key, message)
    return hmac.compare_digest(
        expected.to_bytes(4, byteorder="big"),
        int(tag32).to_bytes(4, byteorder="big"),
    )
