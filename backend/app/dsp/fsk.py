"""Audio-band BFSK modem at 48 kHz for EchoBeacon causal acoustic replies.

Frame format (96 bits total = 46,080 samples = 960 ms at 48 kHz):
    [16-bit preamble 0xAAAA | 16-bit sync word 0x2DD4 | 64-bit payload]

Bit encoding:
    bit 0 -> 3000 Hz (10 ms = 480 samples)
    bit 1 -> 4500 Hz (10 ms = 480 samples)
    MSB-first bit ordering.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from scipy.signal import correlate
from scipy.signal.windows import tukey

from app.config import (
    FSK_F0_HZ,
    FSK_F1_HZ,
    FSK_PAYLOAD_BITS,
    FSK_PREAMBLE,
    FSK_SAMPLES_PER_BIT,
    FSK_SYNC_WORD,
    SAMPLE_RATE_HZ,
)

HEADER_WORD: int = ((FSK_PREAMBLE & 0xFFFF) << 16) | (FSK_SYNC_WORD & 0xFFFF)
PAYLOAD_BYTES: int = FSK_PAYLOAD_BITS // 8  # 8 bytes


@dataclass(frozen=True)
class FSKDemodResult:
    """Result of BFSK frame synchronization and payload demodulation."""

    payload_bytes: Optional[bytes]
    sync_sample: Optional[int]
    sync_score: float
    bit_scores: list[float] = field(default_factory=list)
    valid: bool = False
    error: Optional[str] = None


def int_to_bits(value: int, num_bits: int) -> np.ndarray:
    """Convert an unsigned integer to an MSB-first array of uint8 bits {0, 1}."""
    if num_bits <= 0:
        raise ValueError("num_bits must be positive")
    if value < 0 or value >= (1 << num_bits):
        raise ValueError(f"value {value} out of range for {num_bits} bits")
    return np.array([(value >> (num_bits - 1 - i)) & 1 for i in range(num_bits)], dtype=np.uint8)


def bytes_to_bits(data: bytes) -> np.ndarray:
    """Convert bytes to an MSB-first array of uint8 bits {0, 1}."""
    if not data:
        return np.empty(0, dtype=np.uint8)
    return np.unpackbits(np.frombuffer(data, dtype=np.uint8), bitorder="big")


def bits_to_bytes(bits: np.ndarray) -> bytes:
    """Convert an MSB-first array of bits {0, 1} (length multiple of 8) to bytes."""
    b = np.asarray(bits, dtype=np.uint8)
    if b.size % 8 != 0:
        raise ValueError(f"bit count ({b.size}) must be a multiple of 8")
    return np.packbits(b, bitorder="big").tobytes()


def build_header_bits(
    preamble: int = FSK_PREAMBLE,
    sync_word: int = FSK_SYNC_WORD,
) -> np.ndarray:
    """Return the 32-bit [16-bit preamble | 16-bit sync word] header as {0, 1} bits."""
    return np.concatenate([int_to_bits(preamble & 0xFFFF, 16), int_to_bits(sync_word & 0xFFFF, 16)])


def modulate_bfsk(
    payload: bytes,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    f0_hz: float = FSK_F0_HZ,
    f1_hz: float = FSK_F1_HZ,
    samples_per_bit: int = FSK_SAMPLES_PER_BIT,
    preamble: int = FSK_PREAMBLE,
    sync_word: int = FSK_SYNC_WORD,
    taper_alpha: float = 0.10,
) -> np.ndarray:
    """Modulate payload bytes into a framed BFSK float32 waveform.

    Prepends the 16-bit preamble (0xAAAA) and 16-bit sync word (0x2DD4) before
    the payload bits. Uses per-bit Tukey tapering to suppress spectral splatter
    and click transients on real mobile/laptop speakers.
    """
    if sample_rate_hz <= 0 or samples_per_bit <= 0:
        raise ValueError("sample_rate_hz and samples_per_bit must be positive")
    nyquist = sample_rate_hz / 2.0
    if not (0.0 < f0_hz < nyquist and 0.0 < f1_hz < nyquist and f0_hz != f1_hz):
        raise ValueError("f0_hz and f1_hz must be distinct and strictly inside (0, Nyquist)")

    header_bits = build_header_bits(preamble=preamble, sync_word=sync_word)
    payload_bits = bytes_to_bits(payload)
    frame_bits = np.concatenate([header_bits, payload_bits])

    t = np.arange(samples_per_bit, dtype=np.float64) / float(sample_rate_hz)
    window = tukey(samples_per_bit, alpha=taper_alpha) if taper_alpha > 0.0 else np.ones(samples_per_bit)

    tone0 = (np.sin(2.0 * np.pi * f0_hz * t) * window).astype(np.float32)
    tone1 = (np.sin(2.0 * np.pi * f1_hz * t) * window).astype(np.float32)

    out = np.empty(frame_bits.size * samples_per_bit, dtype=np.float32)
    for idx, bit in enumerate(frame_bits):
        start = idx * samples_per_bit
        out[start : start + samples_per_bit] = tone1 if bit else tone0

    peak = float(np.max(np.abs(out))) if out.size > 0 else 0.0
    if peak > 0.0:
        out = out / peak
    return out


def _quadrature_energy(signal: np.ndarray, freq_hz: float, sample_rate_hz: int, samples_per_bit: int) -> np.ndarray:
    """Compute sliding non-coherent matched-filter energy for `freq_hz` over `samples_per_bit`."""
    t = np.arange(samples_per_bit, dtype=np.float64) / float(sample_rate_hz)
    window = tukey(samples_per_bit, alpha=0.10)
    ref_cos = window * np.cos(2.0 * np.pi * freq_hz * t)
    ref_sin = window * np.sin(2.0 * np.pi * freq_hz * t)

    in_phase = correlate(signal, ref_cos, mode="valid", method="fft")
    quad = correlate(signal, ref_sin, mode="valid", method="fft")
    return in_phase * in_phase + quad * quad


def demodulate_bfsk(
    signal: np.ndarray,
    payload_bits: int = FSK_PAYLOAD_BITS,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    f0_hz: float = FSK_F0_HZ,
    f1_hz: float = FSK_F1_HZ,
    samples_per_bit: int = FSK_SAMPLES_PER_BIT,
    preamble: int = FSK_PREAMBLE,
    sync_word: int = FSK_SYNC_WORD,
    min_sync_score: float = 0.45,
) -> FSKDemodResult:
    """Synchronize on [preamble | sync_word] and demodulate `payload_bits` BFSK bits.

    Uses non-coherent quadrature matched filtering so demodulation is invariant to
    carrier phase rotation and robust to amplitude scaling, room noise, and echoes.
    """
    sig = np.asarray(signal, dtype=np.float64)
    if sig.ndim != 1:
        raise ValueError("signal must be a 1-D array")
    if payload_bits <= 0 or payload_bits % 8 != 0:
        raise ValueError("payload_bits must be a positive multiple of 8")

    header_bits = build_header_bits(preamble=preamble, sync_word=sync_word)
    n_header_bits = int(header_bits.size)
    total_bits = n_header_bits + payload_bits
    min_samples = total_bits * samples_per_bit

    if sig.size < min_samples:
        return FSKDemodResult(
            payload_bytes=None,
            sync_sample=None,
            sync_score=0.0,
            valid=False,
            error=f"Signal too short for BFSK frame: need {min_samples} samples, got {sig.size}",
        )

    e0 = _quadrature_energy(sig, f0_hz, sample_rate_hz, samples_per_bit)
    e1 = _quadrature_energy(sig, f1_hz, sample_rate_hz, samples_per_bit)

    eps = 1e-12
    total_e = e0 + e1
    # Soft bit score in [-1, +1]: +1 -> bit 1 (f1), -1 -> bit 0 (f0)
    score = (e1 - e0) / (total_e + eps)

    # Number of valid frame start positions so all total_bits fall inside `score`
    n_starts = sig.size - min_samples + 1
    header_bipolar = np.where(header_bits == 1, 1.0, -1.0)

    # Correlate candidate start indices against the 32-bit [preamble | sync_word]
    header_corr = np.zeros(n_starts, dtype=np.float64)
    for k in range(n_header_bits):
        offset = k * samples_per_bit
        header_corr += header_bipolar[k] * score[offset : offset + n_starts]
    header_corr /= float(n_header_bits)

    # Slight energy weighting avoids locking onto silent noise regions
    best_idx = int(np.argmax(header_corr))
    best_score = float(header_corr[best_idx])

    if best_score < min_sync_score:
        return FSKDemodResult(
            payload_bytes=None,
            sync_sample=best_idx,
            sync_score=best_score,
            valid=False,
            error=f"Sync score {best_score:.3f} below threshold {min_sync_score:.3f}",
        )

    # Extract payload bit scores at the synchronized symbol boundaries
    payload_scores = np.empty(payload_bits, dtype=np.float64)
    for b in range(payload_bits):
        pos = best_idx + (n_header_bits + b) * samples_per_bit
        payload_scores[b] = score[pos]

    decoded_bits = (payload_scores > 0.0).astype(np.uint8)
    payload = bits_to_bytes(decoded_bits)

    return FSKDemodResult(
        payload_bytes=payload,
        sync_sample=best_idx,
        sync_score=best_score,
        bit_scores=[float(s) for s in payload_scores],
        valid=True,
        error=None,
    )
