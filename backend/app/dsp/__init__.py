"""Digital signal processing modules for EchoBeacon acoustic ranging."""

from app.dsp.chirp import generate_chirp
from app.dsp.correlation import (
    CorrelationPeak,
    CorrelationResult,
    compute_local_ncc,
    detect_earliest_peak,
    fft_cross_correlate,
)
from app.dsp.filtering import bandpass_filter, design_bandpass_sos
from app.dsp.fsk import FSKDemodResult, bits_to_bytes, build_header_bits, bytes_to_bits, demodulate_bfsk, modulate_bfsk
from app.dsp.ranging import (
    CausalRangeResult,
    RangeResult,
    TrendTracker,
    analyze_causal_exchange,
    compute_distance_m,
    samples_for_distance,
)
from app.dsp.snr import estimate_noise_floor_db, estimate_snr_db

__all__ = [
    "generate_chirp",
    "design_bandpass_sos",
    "bandpass_filter",
    "estimate_noise_floor_db",
    "estimate_snr_db",
    "CorrelationPeak",
    "CorrelationResult",
    "fft_cross_correlate",
    "compute_local_ncc",
    "detect_earliest_peak",
    "FSKDemodResult",
    "build_header_bits",
    "bytes_to_bits",
    "bits_to_bytes",
    "modulate_bfsk",
    "demodulate_bfsk",
    "RangeResult",
    "CausalRangeResult",
    "TrendTracker",
    "compute_distance_m",
    "samples_for_distance",
    "analyze_causal_exchange",
]
