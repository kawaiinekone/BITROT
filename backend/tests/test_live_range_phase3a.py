"""Software verification tests for Phase 3A stabilization of backend/live_range.py."""

from __future__ import annotations

import numpy as np
import pytest

import live_range as lr


def _build_synthetic_reply(cfg: dict, dt_phone_s: float) -> np.ndarray:
    down = lr.make_chirp(lr.FS, cfg["f1"], cfg["f0"], lr.CHIRP_DURATION_S)
    gap = np.zeros(int(lr.FS * 0.03), dtype=np.float32)
    bit_n = int(lr.FS * 0.035)
    dt_tenths = int(round(dt_phone_s * 10000))
    hi, lo = (dt_tenths >> 8) & 0xFF, dt_tenths & 0xFF
    crc = lr.crc8(hi, lo)
    bits = [1, 0]
    for byte in (hi, lo, crc):
        for b in range(7, -1, -1):
            bits.append((byte >> b) & 1)
    pkt = np.zeros(len(bits) * bit_n, dtype=np.float32)
    t = np.arange(bit_n) / lr.FS
    win = np.hanning(bit_n)
    for i, bit in enumerate(bits):
        f = cfg["b1"] if bit else cfg["b0"]
        pkt[i * bit_n : (i + 1) * bit_n] = (0.90 * np.sin(2 * np.pi * f * t) * win).astype(np.float32)
    return np.concatenate([down, gap, pkt]).astype(np.float32)


def test_ring_buffer_wraparound_monotonic_and_stale_rejection() -> None:
    cap = lr.ContinuousRingCapture(sample_rate=48000, blocksize=512, ring_seconds=0.1)  # 4800 samples
    total = 0
    for _ in range(15):  # 7680 samples -> wraps past 4800 capacity
        block = np.arange(total, total + 512, dtype=np.float32)[:, None]
        cap._callback(block, 512, None, "")
        total += 512

    snap = cap.snapshot()
    assert snap["total_samples"] == 7680
    assert snap["overflow_count"] == 0

    # Valid read spanning wrap-around boundary
    data, ok, reason = cap.read_range(4000, 5600)
    assert ok is True and reason == "ok"
    assert np.array_equal(data, np.arange(4000, 5600, dtype=np.float32))

    # Stale/overwritten read must be rejected
    _, ok_stale, reason_stale = cap.read_range(0, 1000)
    assert ok_stale is False and "stale_overwritten" in reason_stale

    # Insufficient future read must be rejected
    _, ok_future, reason_future = cap.read_range(7000, 8000)
    assert ok_future is False and "insufficient_data" in reason_future

    # Overflow status flag must be counted
    cap._callback(np.zeros((512, 1), dtype=np.float32), 512, None, "input overflow")
    assert cap.snapshot()["overflow_count"] == 1


@pytest.mark.parametrize("band", ["clean", "sweet", "legacy"])
def test_analyze_capture_window_handshake_and_multipath(band: str) -> None:
    rng = np.random.default_rng(12)
    cfg = lr.BANDS[band]
    up = lr.make_chirp(lr.FS, cfg["f0"], cfg["f1"], lr.CHIRP_DURATION_S)
    down = lr.make_chirp(lr.FS, cfg["f1"], cfg["f0"], lr.CHIRP_DURATION_S)

    dt_phone_s = 0.310
    true_rtt_air_s = (2.0 * 3.0) / lr.SPEED_OF_SOUND
    n_self_true = int(0.20 * lr.FS)
    n_reply_true = n_self_true + int(round((dt_phone_s + true_rtt_air_s) * lr.FS))
    reply = _build_synthetic_reply(cfg, dt_phone_s)

    total = n_reply_true + len(reply) + int(0.10 * lr.FS)
    sig = rng.normal(0.0, 0.01, size=total).astype(np.float32)
    # Outgoing self-chirp + delayed stronger wall reflection (+25 ms)
    sig[n_self_true : n_self_true + len(up)] += 0.70 * up
    refl = int(0.025 * lr.FS)
    sig[n_self_true + refl : n_self_true + refl + len(up)] += 0.90 * up
    # Incoming reply + delayed stronger wall reflection (+25 ms)
    sig[n_reply_true : n_reply_true + len(reply)] += 0.65 * reply
    sig[n_reply_true + refl : n_reply_true + refl + len(down)] += 0.85 * down

    res = lr.analyze_capture_window(
        rec=sig,
        start_abs_index=10_000,
        cfg=cfg,
        up_tpl=up,
        down_tpl=down,
        cal_offset_m=0.0,
        self_search_lo=int(0.13 * lr.FS),
        self_search_hi=int(0.50 * lr.FS),
        noise_end=int(0.12 * lr.FS),
        check_wrong_band=False,
    )
    assert res.valid is True, res.status
    assert res.result_state == "locked_provisional"
    assert res.provisional is True
    assert res.self_index == 10_000 + res.n_self
    assert res.down_index == 10_000 + res.n_reply
    assert abs(res.n_self - n_self_true) <= 5
    assert abs(res.n_reply - n_reply_true) <= 5
    assert res.distance_m is not None
    assert abs(res.distance_m - 3.0) < 0.05


def test_analyze_capture_distinguishes_low_snr_vs_correlation_failure() -> None:
    rng = np.random.default_rng(3)
    cfg = lr.BANDS["clean"]
    up = lr.make_chirp(lr.FS, cfg["f0"], cfg["f1"], lr.CHIRP_DURATION_S)
    down = lr.make_chirp(lr.FS, cfg["f1"], cfg["f0"], lr.CHIRP_DURATION_S)

    total = int(2.1 * lr.FS)
    n_self = int(0.18 * lr.FS)

    # 1. Pure quiet noise -> low_energy_or_no_reply
    quiet = rng.normal(0.0, 0.005, size=total).astype(np.float32)
    quiet[n_self : n_self + len(up)] += 0.8 * up
    r_quiet = lr.analyze_capture_window(
        quiet, 0, cfg, up, down,
        self_search_lo=int(0.12 * lr.FS), self_search_hi=int(0.45 * lr.FS),
        noise_end=int(0.10 * lr.FS), check_wrong_band=False,
    )
    assert r_quiet.valid is False
    assert r_quiet.result_state == "low_energy_or_no_reply"

    # 2. Loud in-band tone burst (high SNR, wrong waveform) -> correlation_failure
    loud = rng.normal(0.0, 0.005, size=total).astype(np.float32)
    loud[n_self : n_self + len(up)] += 0.8 * up
    t = np.arange(len(down)) / lr.FS
    burst_start = n_self + int(0.50 * lr.FS)
    loud[burst_start : burst_start + len(down)] += (0.5 * np.sin(2 * np.pi * 7500.0 * t)).astype(np.float32)
    r_loud = lr.analyze_capture_window(
        loud, 0, cfg, up, down,
        self_search_lo=int(0.12 * lr.FS), self_search_hi=int(0.45 * lr.FS),
        noise_end=int(0.10 * lr.FS), check_wrong_band=False,
    )
    assert r_loud.valid is False
    assert r_loud.result_state == "correlation_failure"
    assert r_loud.snr_db >= 6.0


def test_analyze_capture_rejects_negative_distance_without_clamping() -> None:
    rng = np.random.default_rng(5)
    cfg = lr.BANDS["clean"]
    up = lr.make_chirp(lr.FS, cfg["f0"], cfg["f1"], lr.CHIRP_DURATION_S)

    # Phone claims dt_phone = 0.80 s, larger than dt_laptop = 0.50 s -> negative raw distance
    reply = _build_synthetic_reply(cfg, 0.800)
    n_self = int(0.18 * lr.FS)
    n_reply = n_self + int(0.500 * lr.FS)
    total = n_reply + len(reply) + int(0.10 * lr.FS)

    sig = rng.normal(0.0, 0.005, size=total).astype(np.float32)
    sig[n_self : n_self + len(up)] += 0.8 * up
    sig[n_reply : n_reply + len(reply)] += 0.8 * reply

    res = lr.analyze_capture_window(
        sig, 0, cfg, up, lr.make_chirp(lr.FS, cfg["f1"], cfg["f0"], lr.CHIRP_DURATION_S),
        self_search_lo=int(0.12 * lr.FS), self_search_hi=int(0.45 * lr.FS),
        noise_end=int(0.10 * lr.FS), check_wrong_band=False,
    )
    assert res.valid is False
    assert res.result_state == "outlier_rejected"
    assert res.distance_m is None
    assert res.raw_distance_m is not None and res.raw_distance_m < 0.0


def test_local_chirp_test_rejects_noise_false_positives(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = lr.BANDS["clean"]
    up = lr.make_chirp(lr.FS, cfg["f0"], cfg["f1"], lr.CHIRP_DURATION_S)
    down = lr.make_chirp(lr.FS, cfg["f1"], cfg["f0"], lr.CHIRP_DURATION_S)

    # Simulate analyze_capture_window returning a noise argmax (self_ncc=0.118)
    fake_res = lr.PingResult(
        valid=False, distance_m=None, raw_distance_m=None, snr_db=-120.0,
        status="Self-chirp not detected (self_ncc=0.12)", result_state="self_chirp_not_found",
        self_ncc=0.118, down_ncc=0.0, self_index=None, down_index=None,
        n_self=23400, n_reply=None, dt_laptop_s=None, dt_phone_s=None,
        play_req_mono=1.0, play_done_mono=1.24,
    )
    monkeypatch.setattr(lr, "run_ping", lambda *args, **kwargs: fake_res)
    monkeypatch.setattr(lr.time, "sleep", lambda *_: None)

    cap = lr.ContinuousRingCapture(sample_rate=48000, blocksize=4096)
    player = lr.AsyncPlayer(sample_rate=48000, blocksize=4096)
    rc = lr.run_local_chirp_test(cap, player, cfg, up, down, n_trials=3)
    assert rc == 1
