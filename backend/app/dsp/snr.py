"""Noise-floor and SNR estimation in decibels."""

from __future__ import annotations

import math
from typing import Optional

import numpy as np


def _rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def estimate_noise_floor_db(
    signal: np.ndarray,
    frame_size: int = 480,
    percentile: float = 25.0,
) -> Optional[float]:
    """Estimate background noise floor in dBFS using lower-percentile frame RMS.

    Returns None when the signal is empty or contains non-finite values.
    """
    x = np.asarray(signal, dtype=np.float64)
    if x.size == 0 or not np.all(np.isfinite(x)):
        return None

    if x.size < frame_size:
        rms = _rms(x)
    else:
        n_frames = x.size // frame_size
        frames = x[: n_frames * frame_size].reshape(n_frames, frame_size)
        frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
        rms = float(np.percentile(frame_rms, percentile))

    if rms <= 1e-12:
        return -120.0
    db = 20.0 * math.log10(rms)
    return db if math.isfinite(db) else None


def estimate_snr_db(
    signal: np.ndarray,
    noise: Optional[np.ndarray] = None,
    frame_size: int = 480,
    noise_percentile: float = 25.0,
    signal_percentile: float = 95.0,
) -> Optional[float]:
    """Estimate Signal-to-Noise Ratio (SNR) in dB.

    If `noise` is provided, computes 20*log10(rms(signal) / rms(noise)).
    Otherwise estimates signal and noise frames from `signal` using upper/lower percentiles.
    Never returns NaN or Inf; returns None if estimation is invalid.
    """
    x = np.asarray(signal, dtype=np.float64)
    if x.size == 0 or not np.all(np.isfinite(x)):
        return None

    if noise is not None:
        n = np.asarray(noise, dtype=np.float64)
        if n.size == 0 or not np.all(np.isfinite(n)):
            return None
        sig_rms = _rms(x)
        noise_rms = _rms(n)
    else:
        if x.size < frame_size:
            return None
        n_frames = x.size // frame_size
        frames = x[: n_frames * frame_size].reshape(n_frames, frame_size)
        frame_rms = np.sqrt(np.mean(np.square(frames), axis=1))
        noise_rms = float(np.percentile(frame_rms, noise_percentile))
        sig_rms = float(np.percentile(frame_rms, signal_percentile))

    if sig_rms <= 0.0:
        return None
    if noise_rms <= 1e-12:
        # Pure signal with effectively zero noise floor: cap cleanly at 120 dB
        return 120.0

    snr_db = 20.0 * math.log10(sig_rms / noise_rms)
    if not math.isfinite(snr_db):
        return None
    return float(max(-120.0, min(120.0, snr_db)))
