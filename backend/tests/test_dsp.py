"""Unit tests for app.dsp: chirp, filtering, snr, correlation/multipath, and ranging."""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.config import CHIRP_NUM_SAMPLES, LOCKOUT_SAMPLES, SAMPLE_RATE_HZ
from app.dsp.chirp import generate_chirp
from app.dsp.correlation import detect_earliest_peak
from app.dsp.filtering import bandpass_filter
from app.dsp.ranging import TrendTracker, compute_distance_m, samples_for_distance
from app.dsp.snr import estimate_noise_floor_db, estimate_snr_db
from app.models import Trend


def test_chirp_properties_and_determinism() -> None:
    c1 = generate_chirp()
    c2 = generate_chirp()

    assert c1.shape == (CHIRP_NUM_SAMPLES,)
    assert c1.shape == (7200,)
    assert c1.dtype == np.float32
    assert np.array_equal(c1, c2)
    assert np.isclose(np.max(np.abs(c1)), 1.0, atol=1e-6)
    # Tapered window brings endpoints to zero
    assert abs(float(c1[0])) < 1e-4
    assert abs(float(c1[-1])) < 1e-4

    # Dominant spectral energy sits inside 2000-6000 Hz
    freqs = np.fft.rfftfreq(c1.size, d=1.0 / SAMPLE_RATE_HZ)
    mag2 = np.abs(np.fft.rfft(c1)) ** 2
    in_band = (freqs >= 1900.0) & (freqs <= 6100.0)
    assert float(np.sum(mag2[in_band]) / np.sum(mag2)) > 0.98


def test_bandpass_filter_attenuates_out_of_band() -> None:
    n = 4800
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE_HZ
    low_tone = np.sin(2.0 * np.pi * 500.0 * t)
    mid_tone = np.sin(2.0 * np.pi * 4000.0 * t)
    high_tone = np.sin(2.0 * np.pi * 12000.0 * t)

    y_low = bandpass_filter(low_tone)
    y_mid = bandpass_filter(mid_tone)
    y_high = bandpass_filter(high_tone)

    rms = lambda x: float(np.sqrt(np.mean(np.square(x))))  # noqa: E731
    assert rms(y_mid) > 0.65
    assert rms(y_low) < 0.05
    assert rms(y_high) < 0.05


def test_snr_estimator_handles_valid_and_silent_signals() -> None:
    rng = np.random.default_rng(42)
    n = 4800
    noise = 0.01 * rng.standard_normal(n)
    t = np.arange(n) / SAMPLE_RATE_HZ
    sig = 0.2 * np.sin(2.0 * np.pi * 3500.0 * t) + noise

    snr_db = estimate_snr_db(sig, noise=noise)
    assert snr_db is not None
    assert math.isfinite(snr_db)
    assert snr_db > 20.0

    # Pure silence must never return NaN or Inf
    silence = np.zeros(n, dtype=np.float32)
    assert estimate_snr_db(silence) is None
    floor = estimate_noise_floor_db(silence)
    assert floor is not None and math.isfinite(floor)


def test_correlation_locks_onto_earliest_peak_over_louder_multipath() -> None:
    chirp = generate_chirp()
    buf = np.zeros(14_000, dtype=np.float32)

    direct_start = 1000
    multipath_start = 2500  # 1500 samples later (> 720 lockout)
    buf[direct_start : direct_start + chirp.size] += 0.6 * chirp
    buf[multipath_start : multipath_start + chirp.size] += 1.0 * chirp

    result = detect_earliest_peak(buf, chirp, threshold=0.35, lockout_samples=LOCKOUT_SAMPLES)
    assert result.earliest_peak is not None
    assert abs(result.earliest_peak.sample_index - direct_start) <= 2
    assert len(result.peaks) >= 2
    assert abs(result.peaks[1].sample_index - multipath_start) <= 2


def test_correlation_enforces_15ms_post_detection_lockout() -> None:
    chirp = generate_chirp()
    buf = np.zeros(12_000, dtype=np.float32)

    direct_start = 1000
    close_echo_start = 1400  # only 400 samples later (< 720 lockout = 15 ms)
    buf[direct_start : direct_start + chirp.size] += 0.6 * chirp
    buf[close_echo_start : close_echo_start + chirp.size] += 1.0 * chirp

    result = detect_earliest_peak(buf, chirp, threshold=0.35, lockout_samples=720)
    assert result.earliest_peak is not None
    assert abs(result.earliest_peak.sample_index - direct_start) <= 2
    # Close echo inside the 720-sample lockout window must be suppressed
    assert all(p.sample_index >= result.earliest_peak.sample_index + 720 for p in result.peaks[1:])


@pytest.mark.parametrize("target_m", [1.0, 3.0, 5.0, 10.0])
def test_ranging_accuracy_and_offset(target_m: float) -> None:
    dt_v = 2000
    delta = samples_for_distance(target_m)
    measured = compute_distance_m(dt_v + delta, dt_v)
    assert measured is not None
    # One PCM sample at 48 kHz corresponds to ~3.57 mm round-trip resolution
    assert abs(measured - target_m) < 0.01

    offset_m = 0.25
    delta_with_offset = samples_for_distance(target_m, d_offset_m=offset_m)
    measured_with_offset = compute_distance_m(dt_v + delta_with_offset, dt_v, d_offset_m=offset_m)
    assert measured_with_offset is not None
    assert abs(measured_with_offset - target_m) < 0.01


def test_ranging_rejects_negative_and_invalid_distances() -> None:
    assert compute_distance_m(100, 500) is None
    assert compute_distance_m(500, 500, d_offset_m=0.5) is None
    assert compute_distance_m(500, 500, sample_rate_hz=0) is None
    assert compute_distance_m(500, 500, speed_of_sound_mps=-1.0) is None
    # Optional clamp-to-zero mode
    assert compute_distance_m(100, 500, clamp_negative_to_zero=True) == 0.0


def test_trend_tracker() -> None:
    tracker = TrendTracker(window_size=4, deadband_m=0.05)
    assert tracker.update(None) == Trend.UNKNOWN
    assert tracker.update(5.0) == Trend.UNKNOWN
    assert tracker.update(4.5) == Trend.CLOSER
    assert tracker.update(4.0) == Trend.CLOSER

    tracker.reset()
    assert tracker.update(2.0) == Trend.UNKNOWN
    assert tracker.update(2.5) == Trend.FARTHER

    tracker.reset()
    assert tracker.update(3.0) == Trend.UNKNOWN
    assert tracker.update(3.01) == Trend.STABLE
