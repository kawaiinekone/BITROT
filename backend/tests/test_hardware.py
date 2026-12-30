"""Unit tests for app.hardware (serial_bridge, bearing) and app.modes."""

from __future__ import annotations

import math

import pytest

from app.config import MIC_POSITIONS_M, SAMPLE_RATE_HZ, SPEED_OF_SOUND_MPS
from app.hardware.bearing import solve_bearing_deg
from app.hardware.serial_bridge import (
    FRAME_SIZE,
    SerialFrame,
    SerialStreamParser,
    encode_frame,
)
from app.modes.live_audio import LiveAudioWrapper
from app.modes.replay import ReplayLogGenerator
from app.modes.sim_fpga import SimFpgaGenerator


def test_serial_frame_parse_and_resync() -> None:
    f1 = SerialFrame(dt12=100, dt13=250, dt14=375, sha3_pass=True)
    f2 = SerialFrame(dt12=0x01020304, dt13=55, dt14=0, sha3_pass=False)

    b1 = encode_frame(f1.dt12, f1.dt13, f1.dt14, f1.sha3_pass)
    b2 = encode_frame(f2.dt12, f2.dt13, f2.dt14, f2.sha3_pass)
    assert len(b1) == FRAME_SIZE == 15
    assert b1[0] == 0xAA and b1[-1] == 0x55

    parser = SerialStreamParser()
    # Leading garbage including false 0xAA sync bytes + partial delivery
    noise = b"\x00\xff\xaa\x11\x22\x33\xaa"
    stream = noise + b1 + b"\xde\xad\xbe" + b2

    parsed: list[SerialFrame] = []
    for i in range(0, len(stream), 4):
        parsed.extend(parser.feed(stream[i : i + 4]))

    assert parsed == [f1, f2]
    assert parser.frames_parsed == 2
    assert parser.dropped_bytes >= len(noise) + 3


@pytest.mark.parametrize("angle_deg", [0.0, 45.0, 90.0, 150.0, 210.0, 315.0])
def test_tdoa_bearing_solver_accuracy(angle_deg: float) -> None:
    rad = math.radians(angle_deg)
    ux, uy = math.cos(rad), math.sin(rad)

    p1, p2, p3 = MIC_POSITIONS_M
    dt12 = -((p2[0] - p1[0]) * ux + (p2[1] - p1[1]) * uy) * SAMPLE_RATE_HZ / SPEED_OF_SOUND_MPS
    dt13 = -((p3[0] - p1[0]) * ux + (p3[1] - p1[1]) * uy) * SAMPLE_RATE_HZ / SPEED_OF_SOUND_MPS

    est = solve_bearing_deg(dt12, dt13)
    assert est is not None
    assert 0.0 <= est < 360.0
    diff = min(abs(est - angle_deg), 360.0 - abs(est - angle_deg))
    assert diff < 1e-3


def test_tdoa_bearing_solver_degenerate_inputs() -> None:
    collinear = ((0.0, 0.0), (0.1, 0.0), (0.2, 0.0))
    assert solve_bearing_deg(1.0, 2.0, mic_positions_m=collinear) is None
    assert solve_bearing_deg(0.0, 0.0) is None
    assert solve_bearing_deg(float("nan"), 1.0) is None


def test_sim_fpga_and_replay_determinism() -> None:
    s1, s2 = SimFpgaGenerator(), SimFpgaGenerator()
    for _ in range(5):
        p1, p2 = s1.next_packet(), s2.next_packet()
        assert p1 == p2
        assert p1.hmac_sha3_verified is True
        assert p1.distance_m is not None and math.isfinite(p1.distance_m)
        assert p1.bearing_deg is not None and 0.0 <= p1.bearing_deg < 360.0

    r1, r2 = ReplayLogGenerator(), ReplayLogGenerator()
    for _ in range(6):
        assert r1.next_packet() == r2.next_packet()


def test_live_audio_wrapper_graceful_probe() -> None:
    wrapper = LiveAudioWrapper()
    assert isinstance(wrapper.available, bool)
    if not wrapper.available:
        assert wrapper.start_capture() is False
    wrapper.stop_capture()
