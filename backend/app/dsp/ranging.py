"""Two-way acoustic ranging using raw PCM sample counts and trend estimation."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.config import (
    DEFAULT_D_OFFSET_M,
    DEFAULT_PEAK_THRESHOLD,
    LOCKOUT_SAMPLES,
    MAX_RANGE_M,
    SAMPLE_RATE_HZ,
    SPEED_OF_SOUND_MPS,
)
from app.dsp.chirp import generate_chirp
from app.dsp.correlation import detect_earliest_peak
from app.dsp.filtering import bandpass_filter
from app.dsp.fsk import demodulate_bfsk
from app.models import Trend
from app.victim.packet import PacketError, VictimPacket


@dataclass(frozen=True)
class RangeResult:
    distance_m: Optional[float]
    raw_distance_m: Optional[float]
    delta_samples: int
    valid: bool
    trend: Trend


@dataclass(frozen=True)
class CausalRangeResult:
    """Result of a pure-acoustic two-way causal ranging exchange on the rescuer."""

    distance_m: Optional[float]
    t_r_tx: Optional[int]
    t_r_rx: Optional[int]
    dt_r_samples: Optional[int]
    dt_v_samples: Optional[int]
    packet: Optional[VictimPacket]
    crc_valid: bool
    auth_valid: bool
    sync_score: float
    sync_sample: Optional[int]
    valid: bool
    error: Optional[str] = None


def samples_for_distance(
    distance_m: float,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    speed_of_sound_mps: float = SPEED_OF_SOUND_MPS,
    d_offset_m: float = DEFAULT_D_OFFSET_M,
) -> int:
    """Compute round-trip excess PCM sample count (dt_r - dt_v) for a target distance."""
    round_trip_s = (2.0 * (distance_m + d_offset_m)) / speed_of_sound_mps
    return int(round(round_trip_s * sample_rate_hz))


def compute_distance_m(
    dt_r_samples: int,
    dt_v_samples: int,
    d_offset_m: float = DEFAULT_D_OFFSET_M,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    speed_of_sound_mps: float = SPEED_OF_SOUND_MPS,
    max_distance_m: float = MAX_RANGE_M,
    clamp_negative_to_zero: bool = False,
) -> Optional[float]:
    """Compute one-way distance in meters from raw PCM sample counts.

    Formula:
        d = (343.0 / 2.0) * ((dt_r - dt_v) / 48000.0) - d_offset

    Rejects negative/invalid/non-finite/out-of-range distances by returning None
    (or clamps negative distances to 0.0 if `clamp_negative_to_zero=True`).
    """
    if sample_rate_hz <= 0 or speed_of_sound_mps <= 0:
        return None

    delta = dt_r_samples - dt_v_samples
    d = (speed_of_sound_mps / 2.0) * (float(delta) / float(sample_rate_hz)) - d_offset_m

    if not math.isfinite(d):
        return None
    if d < 0.0:
        return 0.0 if clamp_negative_to_zero else None
    if d > max_distance_m:
        return None
    return float(d)


class TrendTracker:
    """Estimates range motion trend from recent valid distance measurements."""

    def __init__(self, window_size: int = 5, deadband_m: float = 0.08) -> None:
        if window_size < 2:
            raise ValueError("window_size must be >= 2")
        self._history: deque[float] = deque(maxlen=window_size)
        self._deadband_m = deadband_m

    def reset(self) -> None:
        self._history.clear()

    def update(self, distance_m: Optional[float]) -> Trend:
        if distance_m is None or not math.isfinite(distance_m) or distance_m < 0.0:
            return Trend.UNKNOWN

        self._history.append(float(distance_m))
        if len(self._history) < 2:
            return Trend.UNKNOWN

        delta = self._history[-1] - self._history[0]
        if delta < -self._deadband_m:
            return Trend.CLOSER
        if delta > self._deadband_m:
            return Trend.FARTHER
        return Trend.STABLE

    @property
    def last_distance_m(self) -> Optional[float]:
        return self._history[-1] if self._history else None


def analyze_causal_exchange(
    rescuer_mic: np.ndarray,
    key: bytes,
    chirp_template: Optional[np.ndarray] = None,
    nonce: bytes = b"",
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    speed_of_sound_mps: float = SPEED_OF_SOUND_MPS,
    d_offset_m: float = DEFAULT_D_OFFSET_M,
    max_distance_m: float = MAX_RANGE_M,
    tx_search_end: Optional[int] = None,
    self_echo_blank_samples: int = LOCKOUT_SAMPLES,
    peak_threshold: float = DEFAULT_PEAK_THRESHOLD,
    lockout_samples: int = LOCKOUT_SAMPLES,
    min_sync_score: float = 0.45,
) -> CausalRangeResult:
    """Process a rescuer's continuous mic buffer for a pure-acoustic causal exchange.

    Steps:
        1. Detect `t_r_tx` (earliest peak of rescuer's self-heard outgoing chirp).
        2. Apply self-echo blanking for `self_echo_blank_samples` after `t_r_tx`.
        3. Detect `t_r_rx` (earliest peak of Victim Part 1 reply chirp).
        4. Demodulate Part 2 BFSK packet after Part 1 chirp to extract `dt_v`.
        5. Verify CRC-16 parity and HMAC-SHA3-256 authentication tag.
        6. Compute:
               distance_m = (c / 2.0) * (((t_r_rx - t_r_tx) - dt_v) / fs) - d_offset
    """
    sig = np.asarray(rescuer_mic, dtype=np.float32)
    if sig.ndim != 1 or sig.size == 0:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=None,
            t_r_rx=None,
            dt_r_samples=None,
            dt_v_samples=None,
            packet=None,
            crc_valid=False,
            auth_valid=False,
            sync_score=0.0,
            sync_sample=None,
            valid=False,
            error="Empty or non-1D rescuer mic buffer",
        )

    tpl = chirp_template if chirp_template is not None else generate_chirp(sample_rate_hz=sample_rate_hz)
    filtered = bandpass_filter(sig, sample_rate_hz=sample_rate_hz)

    # 1. Detect t_r_tx (self-heard outgoing chirp)
    tx_end = int(tx_search_end) if tx_search_end is not None else filtered.size
    tx_slice = filtered[: min(tx_end, filtered.size)]
    tx_corr = detect_earliest_peak(
        tx_slice,
        tpl,
        threshold=peak_threshold,
        lockout_samples=lockout_samples,
    )
    if tx_corr.earliest_peak is None:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=None,
            t_r_rx=None,
            dt_r_samples=None,
            dt_v_samples=None,
            packet=None,
            crc_valid=False,
            auth_valid=False,
            sync_score=0.0,
            sync_sample=None,
            valid=False,
            error="Could not detect self-heard outgoing chirp (t_r_tx)",
        )
    t_r_tx = tx_corr.earliest_peak.sample_index

    # 2 & 3. Self-echo blanking then detect t_r_rx (earliest peak of Victim Part 1 chirp)
    rx_start = t_r_tx + max(0, int(self_echo_blank_samples))
    if rx_start >= filtered.size:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=t_r_tx,
            t_r_rx=None,
            dt_r_samples=None,
            dt_v_samples=None,
            packet=None,
            crc_valid=False,
            auth_valid=False,
            sync_score=0.0,
            sync_sample=None,
            valid=False,
            error="Buffer ended before victim reply search window",
        )

    rx_corr = detect_earliest_peak(
        filtered[rx_start:],
        tpl,
        threshold=peak_threshold,
        lockout_samples=lockout_samples,
    )
    if rx_corr.earliest_peak is None:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=t_r_tx,
            t_r_rx=None,
            dt_r_samples=None,
            dt_v_samples=None,
            packet=None,
            crc_valid=False,
            auth_valid=False,
            sync_score=0.0,
            sync_sample=None,
            valid=False,
            error="Could not detect Victim Part 1 chirp (t_r_rx)",
        )
    t_r_rx = rx_start + rx_corr.earliest_peak.sample_index
    dt_r_samples = t_r_rx - t_r_tx

    # 4. Demodulate Part 2 BFSK after Victim Part 1 chirp
    fsk_start = min(filtered.size, t_r_rx + tpl.size)
    fsk_res = demodulate_bfsk(
        filtered[fsk_start:],
        sample_rate_hz=sample_rate_hz,
        min_sync_score=min_sync_score,
    )
    sync_abs = (fsk_start + fsk_res.sync_sample) if fsk_res.sync_sample is not None else None
    if not fsk_res.valid or fsk_res.payload_bytes is None:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=t_r_tx,
            t_r_rx=t_r_rx,
            dt_r_samples=dt_r_samples,
            dt_v_samples=None,
            packet=None,
            crc_valid=False,
            auth_valid=False,
            sync_score=fsk_res.sync_score,
            sync_sample=sync_abs,
            valid=False,
            error=fsk_res.error or "BFSK demodulation failed",
        )

    # 5. Decode 64-bit packet (CRC-16) and verify HMAC-SHA3-256 tag
    try:
        packet = VictimPacket.from_bytes(fsk_res.payload_bytes)
    except PacketError as exc:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=t_r_tx,
            t_r_rx=t_r_rx,
            dt_r_samples=dt_r_samples,
            dt_v_samples=None,
            packet=None,
            crc_valid=False,
            auth_valid=False,
            sync_score=fsk_res.sync_score,
            sync_sample=sync_abs,
            valid=False,
            error=f"CRC-16/packet error: {exc}",
        )

    auth_ok = packet.verify_auth(key, nonce=nonce)
    dt_v_samples = packet.dt_v
    if not auth_ok:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=t_r_tx,
            t_r_rx=t_r_rx,
            dt_r_samples=dt_r_samples,
            dt_v_samples=dt_v_samples,
            packet=packet,
            crc_valid=True,
            auth_valid=False,
            sync_score=fsk_res.sync_score,
            sync_sample=sync_abs,
            valid=False,
            error="HMAC-SHA3-256 verification failed",
        )

    # 6. Compute one-way distance compensating for victim turnaround dt_v
    distance_m = compute_distance_m(
        dt_r_samples=dt_r_samples,
        dt_v_samples=dt_v_samples,
        d_offset_m=d_offset_m,
        sample_rate_hz=sample_rate_hz,
        speed_of_sound_mps=speed_of_sound_mps,
        max_distance_m=max_distance_m,
    )
    if distance_m is None:
        return CausalRangeResult(
            distance_m=None,
            t_r_tx=t_r_tx,
            t_r_rx=t_r_rx,
            dt_r_samples=dt_r_samples,
            dt_v_samples=dt_v_samples,
            packet=packet,
            crc_valid=True,
            auth_valid=True,
            sync_score=fsk_res.sync_score,
            sync_sample=sync_abs,
            valid=False,
            error="Computed distance out of valid range",
        )

    return CausalRangeResult(
        distance_m=distance_m,
        t_r_tx=t_r_tx,
        t_r_rx=t_r_rx,
        dt_r_samples=dt_r_samples,
        dt_v_samples=dt_v_samples,
        packet=packet,
        crc_valid=True,
        auth_valid=True,
        sync_score=fsk_res.sync_score,
        sync_sample=sync_abs,
        valid=True,
        error=None,
    )
