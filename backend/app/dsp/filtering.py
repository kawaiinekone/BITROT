"""Bandpass filtering for the 2-6 kHz EchoBeacon acoustic band."""

from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfilt, sosfiltfilt

from app.config import (
    BANDPASS_HIGH_HZ,
    BANDPASS_LOW_HZ,
    BANDPASS_ORDER,
    SAMPLE_RATE_HZ,
)


def design_bandpass_sos(
    low_hz: float = BANDPASS_LOW_HZ,
    high_hz: float = BANDPASS_HIGH_HZ,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    order: int = BANDPASS_ORDER,
) -> np.ndarray:
    """Design a Butterworth bandpass filter in second-order sections (SOS) form."""
    nyquist = sample_rate_hz / 2.0
    if not (0.0 < low_hz < high_hz < nyquist):
        raise ValueError(f"Bandpass limits ({low_hz}, {high_hz}) must satisfy 0 < low < high < {nyquist}")
    return butter(order, [low_hz, high_hz], btype="bandpass", fs=sample_rate_hz, output="sos")


def bandpass_filter(
    signal: np.ndarray,
    low_hz: float = BANDPASS_LOW_HZ,
    high_hz: float = BANDPASS_HIGH_HZ,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    order: int = BANDPASS_ORDER,
    zero_phase: bool = True,
) -> np.ndarray:
    """Apply a 2-6 kHz Butterworth bandpass filter to a 1-D signal.

    Returns float32 array with the same length as input.
    """
    x = np.asarray(signal, dtype=np.float64)
    if x.ndim != 1:
        raise ValueError("bandpass_filter expects a 1-D array")
    if x.size == 0:
        return x.astype(np.float32)

    sos = design_bandpass_sos(low_hz=low_hz, high_hz=high_hz, sample_rate_hz=sample_rate_hz, order=order)
    padlen = 3 * (2 * len(sos) + 1 - min((sos[:, 2] == 0).sum(), (sos[:, 5] == 0).sum()))

    if zero_phase and x.size > padlen:
        y = sosfiltfilt(sos, x)
    else:
        y = sosfilt(sos, x)

    return y.astype(np.float32)
