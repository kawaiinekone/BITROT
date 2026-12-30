"""Unit tests for app.victim: HMAC-SHA3-256, 64-bit packet, and duty-cycled responder."""

from __future__ import annotations

import asyncio
import hashlib
import hmac

import pytest

from app.victim.authentication import compute_hmac_sha3_256, compute_tag32, verify_tag32
from app.victim.packet import PACKET_SIZE_BYTES, PacketError, VictimPacket
from app.victim.responder import ResponderState, VictimResponder


def test_hmac_sha3_256_reference_vectors() -> None:
    key = b"echobeacon-test-key"
    msg = b"\x05\x78test-payload"
    expected_digest = hmac.new(key, msg, hashlib.sha3_256).digest()
    expected_tag32 = int.from_bytes(expected_digest[:4], byteorder="big")

    assert compute_hmac_sha3_256(key, msg) == expected_digest
    assert compute_tag32(key, msg) == expected_tag32
    assert verify_tag32(key, msg, expected_tag32) is True
    assert verify_tag32(key, msg, expected_tag32 ^ 0x00000001) is False
    assert verify_tag32(b"wrong-key", msg, expected_tag32) is False


def test_64bit_packet_roundtrip_and_error_detection() -> None:
    key = b"secret-key-123"
    pkt = VictimPacket.build(sample_gap=1400, key=key)
    raw = pkt.to_bytes()

    assert len(raw) == PACKET_SIZE_BYTES == 8
    decoded = VictimPacket.from_bytes(raw)
    assert decoded == pkt
    assert decoded.verify_auth(key) is True
    assert decoded.verify_auth(b"other-key") is False

    # int64 helper
    assert VictimPacket.from_int64(pkt.to_int64()) == pkt

    # Wrong length rejected
    with pytest.raises(PacketError):
        VictimPacket.from_bytes(raw[:-1])
    with pytest.raises(PacketError):
        VictimPacket.from_bytes(raw + b"\x00")

    # Flipping any single bit across the entire 64-bit packet must fail parity check
    for bit_idx in range(64):
        byte_idx = bit_idx // 8
        mask = 1 << (bit_idx % 8)
        corrupted = bytearray(raw)
        corrupted[byte_idx] ^= mask
        with pytest.raises(PacketError):
            VictimPacket.from_bytes(bytes(corrupted))


@pytest.mark.asyncio
async def test_responder_duty_cycle_and_graceful_cancel() -> None:
    observed_states: list[ResponderState] = []
    responder = VictimResponder(
        listen_s=0.02,
        sleep_s=0.03,
        on_state_change=observed_states.append,
    )

    assert responder.active is False
    assert responder.state == ResponderState.IDLE

    await responder.start()
    await asyncio.sleep(0.08)

    assert responder.is_running is True
    assert ResponderState.LISTENING in observed_states
    assert ResponderState.SLEEPING in observed_states
    assert responder.cycles_completed >= 1

    await responder.stop()
    assert responder.active is False
    assert responder.is_running is False
    assert responder.state == ResponderState.IDLE
