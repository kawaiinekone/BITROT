"""FFT cross-correlation with earliest-peak detection and multipath lockout."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.signal import correlate, hilbert

from app.config import DEFAULT_PEAK_THRESHOLD, LOCKOUT_SAMPLES


@dataclass(frozen=True)
class CorrelationPeak:
    sample_index: int
    score: float
    raw_amplitude: float


@dataclass(frozen=True)
class CorrelationResult:
    earliest_peak: Optional[CorrelationPeak]
    peaks: list[CorrelationPeak] = field(default_factory=list)
    normalized_envelope: np.ndarray = field(default_factory=lambda: np.empty(0, dtype=np.float32))
    lockout_samples: int = LOCKOUT_SAMPLES
    threshold: float = DEFAULT_PEAK_THRESHOLD

    @property
    def peak_scores(self) -> list[float]:
        return [round(p.score, 6) for p in self.peaks]


def fft_cross_correlate(signal: np.ndarray, template: np.ndarray) -> np.ndarray:
    """Compute causal FFT cross-correlation aligned so index k matches template start k.

    When `template` starts at index `k` in `signal`, the returned correlation has
    its peak at index `k` (length == len(signal)).
    """
    sig = np.asarray(signal, dtype=np.float64)
    tpl = np.asarray(template, dtype=np.float64)

    if sig.ndim != 1 or tpl.ndim != 1:
        raise ValueError("signal and template must be 1-D arrays")
    if sig.size == 0 or tpl.size == 0:
        return np.empty(0, dtype=np.float64)

    full = correlate(sig, tpl, mode="full", method="fft")
    start = tpl.size - 1
    return full[start : start + sig.size]


def _envelope_normalized(corr: np.ndarray, template_energy: float) -> np.ndarray:
    if corr.size == 0:
        return np.empty(0, dtype=np.float64)

    # Analytic envelope removes carrier oscillations under the matched-filter main lobe
    env = np.abs(hilbert(corr))
    max_env = float(np.max(env))
    if max_env <= 1e-12 or template_energy <= 1e-12:
        return np.zeros_like(env)

    # Normalize relative to the strongest correlation peak so threshold is in (0, 1]
    return env / max_env


def compute_local_ncc(
    signal: np.ndarray,
    template: np.ndarray,
    sample_index: int,
) -> float:
    """Compute normalized cross-correlation in [0, 1] at `sample_index`.

    Unlike buffer-max normalization, local NCC stays near 0 for quiet hiss and
    short broadband clicks (e.g., keyboard taps) while approaching 1 for a true
    matched chirp regardless of overall gain.
    """
    sig = np.asarray(signal, dtype=np.float64)
    tpl = np.asarray(template, dtype=np.float64)
    if sample_index < 0 or sample_index >= sig.size or tpl.size == 0:
        return 0.0

    end = min(sig.size, sample_index + tpl.size)
    seg = sig[sample_index:end]
    if seg.size == 0:
        return 0.0

    tpl_seg = tpl[: seg.size]
    denom = float(np.sqrt(np.sum(np.square(seg)) * np.sum(np.square(tpl_seg))))
    if denom <= 1e-12:
        return 0.0

    num = float(np.abs(np.dot(seg, tpl_seg)))
    return min(1.0, num / denom)


def detect_earliest_peak(
    signal: np.ndarray,
    template: np.ndarray,
    threshold: float = DEFAULT_PEAK_THRESHOLD,
    lockout_samples: int = LOCKOUT_SAMPLES,
    refine_window: int = 48,
    max_peaks: int = 8,
    min_rms: float = 0.0,
    min_ncc: float = 0.0,
) -> CorrelationResult:
    """Run FFT cross-correlation and lock onto the EARLIEST peak above threshold.

    Scans chronologically left-to-right (never selecting merely the tallest peak).
    After each detection, enforces a post-detection multipath lockout of
    `lockout_samples` (default 720 samples = 15 ms at 48 kHz).

    Optional gating (defaults 0.0 preserve legacy behavior):
      - `min_rms`: reject candidate peaks whose template-length window RMS is below `min_rms`.
      - `min_ncc`: reject candidate peaks whose local normalized cross-correlation is below `min_ncc`.
    """
    if not (0.0 < threshold <= 1.0):
        raise ValueError("threshold must be in (0, 1]")
    if lockout_samples < 0:
        raise ValueError("lockout_samples must be non-negative")
    if min_rms < 0.0:
        raise ValueError("min_rms must be non-negative")
    if not (0.0 <= min_ncc <= 1.0):
        raise ValueError("min_ncc must be in [0, 1]")

    corr = fft_cross_correlate(signal, template)
    if corr.size == 0:
        return CorrelationResult(
            earliest_peak=None,
            peaks=[],
            normalized_envelope=np.empty(0, dtype=np.float32),
            lockout_samples=lockout_samples,
            threshold=threshold,
        )

    sig = np.asarray(signal, dtype=np.float64)
    tpl = np.asarray(template, dtype=np.float64)
    template_energy = float(np.sum(np.square(tpl)))
    env = _envelope_normalized(corr, template_energy)

    peaks: list[CorrelationPeak] = []
    n = env.size
    idx = 0

    while idx < n and len(peaks) < max_peaks:
        if env[idx] >= threshold:
            # Refine slightly forward to sit on the crest of the main lobe
            end_refine = min(n, idx + max(1, refine_window))
            local_slice = env[idx:end_refine]
            peak_offset = int(np.argmax(local_slice))
            peak_idx = idx + peak_offset

            # Also guard against the rare case where the crest is just one sample further
            while peak_idx + 1 < n and env[peak_idx + 1] > env[peak_idx] and (peak_idx + 1 - idx) < lockout_samples:
                peak_idx += 1

            # Optional absolute energy (RMS) and local NCC gates against hiss / key clicks
            if min_rms > 0.0 or min_ncc > 0.0:
                seg_end = min(sig.size, peak_idx + tpl.size)
                seg = sig[peak_idx:seg_end]
                win_rms = float(np.sqrt(np.mean(np.square(seg)))) if seg.size > 0 else 0.0
                if min_rms > 0.0 and win_rms < min_rms:
                    idx = peak_idx + 1
                    continue
                if min_ncc > 0.0 and compute_local_ncc(sig, tpl, peak_idx) < min_ncc:
                    idx = peak_idx + 1
                    continue

            peaks.append(
                CorrelationPeak(
                    sample_index=peak_idx,
                    score=float(env[peak_idx]),
                    raw_amplitude=float(corr[peak_idx]),
                )
            )
            # Enforce post-detection multipath lockout (15 ms = 720 samples at 48 kHz)
            idx = peak_idx + lockout_samples
        else:
            idx += 1

    return CorrelationResult(
        earliest_peak=peaks[0] if peaks else None,
        peaks=peaks,
        normalized_envelope=env.astype(np.float32),
        lockout_samples=lockout_samples,
        threshold=threshold,
    )
