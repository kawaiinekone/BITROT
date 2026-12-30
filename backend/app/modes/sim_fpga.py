"""Deterministic SIM_FPGA telemetry generator."""

from __future__ import annotations

import math

from app.config import RESPONDER_DEFAULT_KEY, SAMPLE_RATE_HZ
from app.dsp.ranging import TrendTracker, compute_distance_m, samples_for_distance
from app.models import OperatingMode, TelemetryPacket
from app.victim.packet import VictimPacket


class SimFpgaGenerator:
    """Produces deterministic simulated FPGA + HMAC-SHA3-256 telemetry frames."""

    def __init__(self, key: bytes = RESPONDER_DEFAULT_KEY, victim_id: str = "VICTIM-001") -> None:
        self._key = bytes(key)
        self._victim_id = victim_id
        self._step_idx: int = 0
        self._trend = TrendTracker(window_size=4, deadband_m=0.05)

    def reset(self) -> None:
        self._step_idx = 0
        self._trend.reset()

    def next_packet(self) -> TelemetryPacket:
        idx = self._step_idx
        self._step_idx += 1

        # Deterministic smooth approach/retreat cycle between 2.0 m and 8.0 m
        target_distance_m = 5.0 + 3.0 * math.sin(idx * 0.25)
        delta_samples = samples_for_distance(target_distance_m, sample_rate_hz=SAMPLE_RATE_HZ)
        dt_v = 1000
        dt_r = dt_v + delta_samples

        distance_m = compute_distance_m(dt_r, dt_v, sample_rate_hz=SAMPLE_RATE_HZ)
        trend = self._trend.update(distance_m)

        # Authenticate sample_gap via genuine HMAC-SHA3-256 truncated to 32 bits
        sample_gap = max(0, min(0xFFFF, delta_samples))
        pkt = VictimPacket.build(sample_gap=sample_gap, key=self._key)
        verified = pkt.verify_auth(self._key)

        bearing_deg = float((35.0 + idx * 7.5) % 360.0)
        snr_db = round(18.5 + 3.5 * math.cos(idx * 0.2), 2)
        corr_peaks = [
            round(0.72 + 0.08 * math.sin(idx * 0.3), 4),
            round(0.95, 4),
            round(0.41 + 0.05 * math.cos(idx * 0.4), 4),
        ]

        return TelemetryPacket(
            mode=OperatingMode.SIM_FPGA,
            victim_id=self._victim_id,
            hmac_sha3_verified=verified,
            distance_m=round(distance_m, 4) if distance_m is not None else None,
            trend=trend,
            bearing_deg=round(bearing_deg, 2),
            snr_db=snr_db,
            corr_peaks=corr_peaks,
        )
