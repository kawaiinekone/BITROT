"""Deterministic linear chirp generator."""

from __future__ import annotations

import numpy as np
from scipy.signal.windows import tukey

from app.config import (
    CHIRP_DURATION_S,
    CHIRP_F_END_HZ,
    CHIRP_F_START_HZ,
    CHIRP_TUKEY_ALPHA,
    SAMPLE_RATE_HZ,
)


def generate_chirp(
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    duration_s: float = CHIRP_DURATION_S,
    f_start_hz: float = CHIRP_F_START_HZ,
    f_end_hz: float = CHIRP_F_END_HZ,
    taper_alpha: float = CHIRP_TUKEY_ALPHA,
) -> np.ndarray:
    """Generate a deterministic, tapered, normalized float32 linear chirp.

    Default parameters yield 7200 samples (150 ms at 48 kHz) sweeping 2000-6000 Hz.
    """
    n_samples = int(round(sample_rate_hz * duration_s))
    if n_samples <= 0:
        raise ValueError("Chirp length must be positive")
    if sample_rate_hz <= 0:
        raise ValueError("Sample rate must be positive")
    if f_start_hz <= 0 or f_end_hz <= 0 or f_end_hz >= sample_rate_hz / 2.0:
        raise ValueError("Chirp frequencies must be strictly within (0, Nyquist)")

    t = np.arange(n_samples, dtype=np.float64) / float(sample_rate_hz)
    chirp_rate = (f_end_hz - f_start_hz) / duration_s
    phase = 2.0 * np.pi * (f_start_hz * t + 0.5 * chirp_rate * t * t)

    window = tukey(n_samples, alpha=taper_alpha)
    sig = np.sin(phase) * window

    peak = float(np.max(np.abs(sig)))
    if peak > 0.0:
        sig = sig / peak

    return sig.astype(np.float32)
