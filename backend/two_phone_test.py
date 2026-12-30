#!/usr/bin/env python3
"""Standalone two-device acoustic ranging test CLI for EchoBeacon (pure sound, zero Wi-Fi/HTTP).

Examples:
    backend/.venv/bin/python backend/two_phone_test.py --mode offline-sim
    backend/.venv/bin/python backend/two_phone_test.py --export-chirp-wav chirp_48k.wav
    backend/.venv/bin/python backend/two_phone_test.py --mode victim
    backend/.venv/bin/python backend/two_phone_test.py --mode rescuer --true-distance 3.0
"""

from __future__ import annotations

import argparse
import math
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

# Allow running directly as `python two_phone_test.py` from backend/ or repo root
_BACKEND_DIR = Path(__file__).resolve().parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.config import (  # noqa: E402
    CHIRP_DURATION_S,
    DEFAULT_D_OFFSET_M,
    FSK_GUARD_GAP_SAMPLES,
    LOCKOUT_SAMPLES,
    RESPONDER_DEFAULT_KEY,
    SAMPLE_RATE_HZ,
    SPEED_OF_SOUND_MPS,
)
from app.dsp.chirp import generate_chirp  # noqa: E402
from app.dsp.correlation import compute_local_ncc, detect_earliest_peak  # noqa: E402
from app.dsp.filtering import bandpass_filter  # noqa: E402
from app.dsp.fsk import demodulate_bfsk  # noqa: E402
from app.dsp.ranging import CausalRangeResult, analyze_causal_exchange  # noqa: E402
from app.dsp.snr import estimate_snr_db  # noqa: E402
from app.victim.packet import PacketError, VictimPacket  # noqa: E402
from app.victim.responder import VictimResponder  # noqa: E402

# Live false-trigger protection defaults
DEFAULT_MIN_RMS: float = 0.003
DEFAULT_MIN_SNR_DB: float = 6.0
DEFAULT_MIN_NCC: float = 0.25
CALIBRATION_DURATION_S: float = 2.0
MIC_STARTUP_DISCARD_S: float = 0.100
REVERB_COOLDOWN_S: float = 0.150


@dataclass(frozen=True)
class GatedDetection:
    """Result of energy/SNR/NCC-gated chirp detection."""

    detected: bool
    sample_index: Optional[int]
    peak_score: float
    ncc: float
    window_rms: float
    ambient_rms: float
    snr_db: Optional[float]
    reason: str = ""


def _signal_rms(samples: np.ndarray) -> float:
    if samples.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))


def _effective_rms_threshold(ambient_rms: float, min_rms: float, min_snr_db: float) -> float:
    snr_ratio = 10.0 ** (min_snr_db / 20.0)
    return max(min_rms, ambient_rms * snr_ratio)


def detect_chirp_gated(
    filtered_signal: np.ndarray,
    chirp_template: np.ndarray,
    ambient_rms: float,
    peak_threshold: float = 0.45,
    min_rms: float = DEFAULT_MIN_RMS,
    min_snr_db: float = DEFAULT_MIN_SNR_DB,
    min_ncc: float = DEFAULT_MIN_NCC,
    lockout_samples: int = LOCKOUT_SAMPLES,
) -> GatedDetection:
    """Detect a chirp only if peak score, local NCC, RMS floor, and SNR all pass."""
    rms_thresh = _effective_rms_threshold(ambient_rms, min_rms, min_snr_db)
    det = detect_earliest_peak(
        filtered_signal,
        chirp_template,
        threshold=peak_threshold,
        lockout_samples=lockout_samples,
        min_rms=rms_thresh,
        min_ncc=min_ncc,
    )
    if det.earliest_peak is None:
        # Compute diagnostic stats at the strongest raw peak for live monitoring
        raw_det = detect_earliest_peak(
            filtered_signal,
            chirp_template,
            threshold=peak_threshold,
            lockout_samples=lockout_samples,
        )
        if raw_det.earliest_peak is None:
            return GatedDetection(False, None, 0.0, 0.0, 0.0, ambient_rms, None, "no peak above threshold")
        idx = raw_det.earliest_peak.sample_index
        seg = filtered_signal[idx : min(filtered_signal.size, idx + chirp_template.size)]
        win_rms = _signal_rms(seg)
        ncc = compute_local_ncc(filtered_signal, chirp_template, idx)
        snr_db = (
            20.0 * math.log10(win_rms / max(ambient_rms, 1e-12))
            if win_rms > 0.0
            else None
        )
        reason = "ncc below min" if ncc < min_ncc else "rms/snr below floor"
        return GatedDetection(False, idx, raw_det.earliest_peak.score, ncc, win_rms, ambient_rms, snr_db, reason)

    peak = det.earliest_peak
    seg = filtered_signal[peak.sample_index : min(filtered_signal.size, peak.sample_index + chirp_template.size)]
    win_rms = _signal_rms(seg)
    ncc = compute_local_ncc(filtered_signal, chirp_template, peak.sample_index)

    if ambient_rms > 1e-12:
        snr_db = 20.0 * math.log10(max(win_rms, 1e-12) / ambient_rms)
    else:
        snr_db = estimate_snr_db(seg)

    if win_rms < rms_thresh:
        return GatedDetection(
            False, peak.sample_index, peak.score, ncc, win_rms, ambient_rms, snr_db,
            f"rms {win_rms:.5f} < thresh {rms_thresh:.5f}",
        )
    if snr_db is None or snr_db < min_snr_db:
        return GatedDetection(
            False, peak.sample_index, peak.score, ncc, win_rms, ambient_rms, snr_db,
            f"snr {snr_db} dB < {min_snr_db:.1f} dB",
        )
    if ncc < min_ncc:
        return GatedDetection(
            False, peak.sample_index, peak.score, ncc, win_rms, ambient_rms, snr_db,
            f"ncc {ncc:.3f} < {min_ncc:.3f}",
        )
    return GatedDetection(True, peak.sample_index, peak.score, ncc, win_rms, ambient_rms, snr_db, "ok")


def calibrate_ambient_noise(
    sd,
    duration_s: float = CALIBRATION_DURATION_S,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    min_rms: float = DEFAULT_MIN_RMS,
    min_snr_db: float = DEFAULT_MIN_SNR_DB,
    label: str = "CAL",
) -> tuple[float, float]:
    """Measure 2-6 kHz room baseline RMS and noise floor (dBFS), discarding mic startup transient."""
    total_s = MIC_STARTUP_DISCARD_S + duration_s
    print(f"[{label}] Calibrating room noise floor for {duration_s:.1f} s (stay quiet)...")
    rec = sd.rec(
        int(round(total_s * sample_rate_hz)),
        samplerate=sample_rate_hz,
        channels=1,
        dtype="float32",
        blocksize=2048,
        blocking=True,
    )
    raw = np.asarray(rec[:, 0], dtype=np.float32)
    discard = int(round(MIC_STARTUP_DISCARD_S * sample_rate_hz))
    stable = raw[discard:] if raw.size > discard else raw
    filt = bandpass_filter(stable, sample_rate_hz=sample_rate_hz)

    ambient_rms = _signal_rms(filt)
    noise_floor_db = 20.0 * math.log10(max(ambient_rms, 1e-12))
    trigger_rms = _effective_rms_threshold(ambient_rms, min_rms, min_snr_db)

    print(
        f"[{label}] Baseline 2-6 kHz RMS = {ambient_rms:.6f} "
        f"| noise floor = {noise_floor_db:.1f} dBFS "
        f"| trigger RMS >= {trigger_rms:.6f} (SNR >= {min_snr_db:.1f} dB, NCC >= {DEFAULT_MIN_NCC:.2f})"
    )
    return ambient_rms, noise_floor_db


def _add_signal(buf: np.ndarray, sig: np.ndarray, start: int, gain: float = 1.0) -> None:
    if start >= buf.size or start + sig.size <= 0:
        return
    src_start = max(0, -start)
    dst_start = max(0, start)
    length = min(sig.size - src_start, buf.size - dst_start)
    if length > 0:
        buf[dst_start : dst_start + length] += float(gain) * sig[src_start : src_start + length]


def export_chirp_wav(output_path: str | Path, sample_rate_hz: int = SAMPLE_RATE_HZ) -> Path:
    """Export the deterministic 150 ms 2-6 kHz chirp as a 16-bit mono PCM WAV file."""
    path = Path(output_path)
    chirp = generate_chirp(sample_rate_hz=sample_rate_hz)
    pcm16 = np.clip(chirp * 32767.0, -32768.0, 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate_hz)
        wf.writeframes(pcm16.tobytes())
    return path


def simulate_two_device_exchange(
    true_distance_m: float = 3.0,
    os_jitter_ms: float = 85.0,
    noise_std: float = 0.04,
    reflection_delay_ms: float = 25.0,
    reflection_gain: float = 1.35,
    d_offset_m: float = DEFAULT_D_OFFSET_M,
    key: bytes = RESPONDER_DEFAULT_KEY,
    seed: int = 42,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
) -> tuple[CausalRangeResult, dict[str, float | int]]:
    """Simulate a full causal two-device pure-acoustic exchange.

    Models:
      - One-way air propagation delay on both rescuer->victim and victim->rescuer legs
      - `os_jitter_ms` real mobile OS speaker playback latency on the victim
      - Delayed wall reflection louder than the direct path (tests earliest-peak lock)
      - Additive Gaussian room noise
      - Victim self-heard turnaround measurement `dt_v = t_v_self - t_v_rx`
      - 80 ms guard gap followed by BFSK-modulated 64-bit HMAC-SHA3-256 packet
    """
    rng = np.random.default_rng(seed)
    chirp = generate_chirp(sample_rate_hz=sample_rate_hz)
    responder = VictimResponder(key=key)

    one_way_delay_samples = int(round((true_distance_m / SPEED_OF_SOUND_MPS) * sample_rate_hz))
    os_jitter_samples = int(round((os_jitter_ms / 1000.0) * sample_rate_hz))
    refl_delay_samples = int(round((reflection_delay_ms / 1000.0) * sample_rate_hz))

    # Ground-truth event timeline (in samples relative to t=0)
    t_r_tx_true = int(0.050 * sample_rate_hz)  # 50 ms lead-in
    t_v_rx_true = t_r_tx_true + one_way_delay_samples
    t_v_self_true = t_v_rx_true + os_jitter_samples  # Victim hears its own Part 1 chirp leave speaker
    t_r_rx_true = t_v_self_true + one_way_delay_samples

    # Estimate total buffer length with ample trailing margin
    fsk_frame_samples = (32 + 64) * int(round(0.010 * sample_rate_hz))  # 46,080 samples
    total_samples = (
        t_r_rx_true
        + chirp.size
        + FSK_GUARD_GAP_SAMPLES
        + fsk_frame_samples
        + refl_delay_samples
        + int(0.100 * sample_rate_hz)
    )

    # --- Victim continuous mic buffer ---
    victim_mic = rng.normal(0.0, noise_std, size=total_samples).astype(np.float32)
    # Incoming rescuer chirp (attenuated by distance; delayed wall reflection is 1.35x louder)
    _add_signal(victim_mic, chirp, t_v_rx_true, gain=0.35)
    _add_signal(victim_mic, chirp, t_v_rx_true + refl_delay_samples, gain=0.35 * reflection_gain)
    # Victim's own Part 1 reply chirp heard acoustically by its own mic (same-device coupling)
    _add_signal(victim_mic, chirp, t_v_self_true, gain=1.00)

    # Victim detects incoming rescuer chirp (t_v_rx) using earliest-peak lock
    victim_filtered = bandpass_filter(victim_mic, sample_rate_hz=sample_rate_hz)
    rx_det = detect_earliest_peak(victim_filtered, chirp, threshold=0.25, lockout_samples=LOCKOUT_SAMPLES)
    if rx_det.earliest_peak is None:
        raise RuntimeError("Simulated victim failed to detect incoming rescuer chirp")
    t_v_rx_est = rx_det.earliest_peak.sample_index

    # Victim measures its exact turnaround dt_v = t_v_self - t_v_rx from continuous mic buffer.
    # Same-device self-chirp is stronger than the distant incoming chirp and its wall reflection,
    # so blanking 15 ms (LOCKOUT_SAMPLES) with threshold=0.65 locks directly onto t_v_self.
    dt_v_measured, t_v_self_est = responder.measure_dt_v(
        victim_mic,
        t_v_rx=t_v_rx_est,
        chirp_template=chirp,
        sample_rate_hz=sample_rate_hz,
        blank_samples=LOCKOUT_SAMPLES,
        threshold=0.65,
        lockout_samples=LOCKOUT_SAMPLES,
    )

    # Victim builds Part 2 BFSK packet after 80 ms guard gap carrying measured dt_v + HMAC-SHA3-256
    reply = responder.build_causal_reply(
        dt_v_samples=dt_v_measured,
        sample_rate_hz=sample_rate_hz,
        guard_gap_samples=FSK_GUARD_GAP_SAMPLES,
    )

    # --- Rescuer continuous mic buffer ---
    rescuer_mic = rng.normal(0.0, noise_std, size=total_samples).astype(np.float32)
    # Self-heard outgoing chirp
    _add_signal(rescuer_mic, chirp, t_r_tx_true, gain=1.00)
    # Victim Part 1 chirp (direct path + louder delayed wall reflection)
    _add_signal(rescuer_mic, reply.part1_chirp, t_r_rx_true, gain=0.80)
    _add_signal(rescuer_mic, reply.part1_chirp, t_r_rx_true + refl_delay_samples, gain=0.80 * reflection_gain)
    # Victim Part 2 BFSK after 80 ms guard gap (direct path + attenuated wall reflection)
    part2_start = t_r_rx_true + reply.part1_chirp.size + reply.guard_gap.size
    _add_signal(rescuer_mic, reply.part2_fsk, part2_start, gain=0.75)
    _add_signal(rescuer_mic, reply.part2_fsk, part2_start + int(0.004 * sample_rate_hz), gain=0.20)

    # Rescuer analyzes the pure-acoustic exchange
    result = analyze_causal_exchange(
        rescuer_mic=rescuer_mic,
        key=key,
        chirp_template=chirp,
        sample_rate_hz=sample_rate_hz,
        d_offset_m=d_offset_m,
        tx_search_end=t_r_tx_true + chirp.size,
        self_echo_blank_samples=LOCKOUT_SAMPLES,
        peak_threshold=0.35,
        lockout_samples=LOCKOUT_SAMPLES,
    )

    meta: dict[str, float | int] = {
        "true_distance_m": true_distance_m,
        "os_jitter_ms": os_jitter_ms,
        "os_jitter_samples": os_jitter_samples,
        "one_way_delay_samples": one_way_delay_samples,
        "t_r_tx_true": t_r_tx_true,
        "t_v_rx_est": t_v_rx_est,
        "t_v_self_est": t_v_self_est,
        "t_r_rx_true": t_r_rx_true,
        "dt_v_measured": dt_v_measured,
    }
    return result, meta


def run_offline_sim(args: argparse.Namespace) -> int:
    result, meta = simulate_two_device_exchange(
        true_distance_m=args.true_distance,
        os_jitter_ms=args.jitter_ms,
        d_offset_m=args.d_offset,
    )
    print("=== EchoBeacon Offline Two-Device Acoustic Simulation ===")
    print(f"True distance     : {args.true_distance:.3f} m")
    print(f"OS playback jitter: {args.jitter_ms:.1f} ms ({meta['os_jitter_samples']} samples)")
    print(f"Victim dt_v       : {meta['dt_v_measured']} samples ({meta['dt_v_measured'] / SAMPLE_RATE_HZ * 1000:.2f} ms)")
    print(f"Rescuer t_r_tx    : {result.t_r_tx} (true {meta['t_r_tx_true']})")
    print(f"Rescuer t_r_rx    : {result.t_r_rx} (true {meta['t_r_rx_true']})")
    print(f"BFSK sync score   : {result.sync_score:.3f}")
    print(f"CRC-16 valid      : {result.crc_valid}")
    print(f"HMAC-SHA3 valid   : {result.auth_valid}")

    if not result.valid or result.distance_m is None:
        print(f"FAIL: {result.error}")
        return 1

    err = abs(result.distance_m - args.true_distance)
    print(f"Estimated distance: {result.distance_m:.4f} m (error = {err:.4f} m)")
    assert err < 0.15, f"Distance error {err:.4f} m exceeded 0.15 m limit"
    print("PASS: distance error < 0.15 m")
    return 0


def _require_sounddevice():
    try:
        import sounddevice as sd  # type: ignore[import-untyped]
    except Exception as exc:
        print(f"ERROR: sounddevice is required for live audio modes: {exc}", file=sys.stderr)
        sys.exit(2)
    return sd


def run_listen_only(args: argparse.Namespace) -> int:
    """Calibrate room noise floor and monitor live RMS/SNR/NCC without transmitting."""
    sd = _require_sounddevice()
    chirp = generate_chirp(sample_rate_hz=SAMPLE_RATE_HZ)
    ambient_rms, _ = calibrate_ambient_noise(
        sd,
        duration_s=CALIBRATION_DURATION_S,
        sample_rate_hz=SAMPLE_RATE_HZ,
        min_rms=args.min_rms,
        min_snr_db=args.min_snr_db,
        label="LISTEN",
    )
    print(f"[LISTEN] Monitoring for {args.listen_seconds:.1f} s (no audio will be played)...")
    captured: list[np.ndarray] = []
    lock = threading.Lock()

    def _callback(indata, frames, time_info, status) -> None:  # noqa: ANN001
        with lock:
            captured.append(np.asarray(indata[:, 0], dtype=np.float32).copy())

    with sd.InputStream(
        samplerate=SAMPLE_RATE_HZ,
        channels=1,
        dtype="float32",
        blocksize=2048,
        callback=_callback,
    ):
        t_start = time.monotonic()
        while (time.monotonic() - t_start) < args.listen_seconds:
            time.sleep(0.25)
            with lock:
                if not captured:
                    continue
                buf = np.concatenate(captured)
                captured.clear()
            if buf.size < chirp.size:
                continue
            filt = bandpass_filter(buf, sample_rate_hz=SAMPLE_RATE_HZ)
            det = detect_chirp_gated(
                filt,
                chirp,
                ambient_rms=ambient_rms,
                peak_threshold=0.45,
                min_rms=args.min_rms,
                min_snr_db=args.min_snr_db,
                min_ncc=args.min_ncc,
            )
            snr_str = f"{det.snr_db:.1f} dB" if det.snr_db is not None else "n/a"
            status = "TRIGGER" if det.detected else f"reject ({det.reason})"
            print(
                f"[LISTEN] rms={det.window_rms:.5f} | snr={snr_str:>8s} | "
                f"ncc={det.ncc:.3f} | score={det.peak_score:.3f} -> {status}"
            )
    return 0


def run_live_victim(args: argparse.Namespace) -> int:
    sd = _require_sounddevice()
    chirp = generate_chirp(sample_rate_hz=SAMPLE_RATE_HZ)
    responder = VictimResponder(key=RESPONDER_DEFAULT_KEY)
    record_s = args.listen_seconds

    ambient_rms, _ = calibrate_ambient_noise(
        sd,
        duration_s=CALIBRATION_DURATION_S,
        sample_rate_hz=SAMPLE_RATE_HZ,
        min_rms=args.min_rms,
        min_snr_db=args.min_snr_db,
        label="VICTIM",
    )

    print(f"[VICTIM] Listening continuously for {record_s:.1f} s at {SAMPLE_RATE_HZ} Hz...")
    print("[VICTIM] Trigger the rescuer chirp now.")
    captured: list[np.ndarray] = []
    lock = threading.Lock()
    suppress_capture = threading.Event()

    def _flush_buffer() -> None:
        with lock:
            captured.clear()

    def _callback(indata, frames, time_info, status) -> None:  # noqa: ANN001
        if suppress_capture.is_set():
            return
        with lock:
            captured.append(np.asarray(indata[:, 0], dtype=np.float32).copy())

    with sd.InputStream(
        samplerate=SAMPLE_RATE_HZ,
        channels=1,
        dtype="float32",
        blocksize=2048,
        callback=_callback,
    ):
        # Discard mic startup transient before enabling detection
        time.sleep(MIC_STARTUP_DISCARD_S)
        _flush_buffer()

        t_start = time.monotonic()
        t_v_rx: Optional[int] = None
        while (time.monotonic() - t_start) < record_s:
            time.sleep(0.05)
            if t_v_rx is None:
                with lock:
                    if not captured:
                        continue
                    buf = np.concatenate(captured)
                if buf.size < chirp.size + 1024:
                    continue

                filt = bandpass_filter(buf, sample_rate_hz=SAMPLE_RATE_HZ)
                det = detect_chirp_gated(
                    filt,
                    chirp,
                    ambient_rms=ambient_rms,
                    peak_threshold=0.45,
                    min_rms=args.min_rms,
                    min_snr_db=args.min_snr_db,
                    min_ncc=args.min_ncc,
                    lockout_samples=LOCKOUT_SAMPLES,
                )
                if not det.detected or det.sample_index is None:
                    continue

                t_v_rx = det.sample_index
                snr_str = f"{det.snr_db:.1f} dB" if det.snr_db is not None else "n/a"
                print(
                    f"[VICTIM] Trigger accepted at sample {t_v_rx} "
                    f"(rms={det.window_rms:.5f}, snr={snr_str}, ncc={det.ncc:.3f}). "
                    f"Waiting {CHIRP_DURATION_S + 0.03:.3f} s for incoming chirp to finish..."
                )
                time.sleep(CHIRP_DURATION_S + 0.03)
                print("[VICTIM] Playing Part 1 chirp...")
                sd.play(chirp, samplerate=SAMPLE_RATE_HZ, blocksize=2048, blocking=False)
                time.sleep(0.35)  # allow Part 1 to exit speaker and hit own mic
                with lock:
                    buf_after = np.concatenate(captured)
                dt_v, t_v_self = responder.measure_dt_v(
                    buf_after,
                    t_v_rx=t_v_rx,
                    chirp_template=chirp,
                    sample_rate_hz=SAMPLE_RATE_HZ,
                    blank_samples=LOCKOUT_SAMPLES,
                    threshold=0.60,
                )
                print(
                    f"[VICTIM] Measured t_v_self={t_v_self}, dt_v={dt_v} samples "
                    f"({dt_v / SAMPLE_RATE_HZ * 1000:.2f} ms)"
                )

                # Suppress & flush mic capture during guard gap + Part 2 playback + 150 ms reverb tail
                suppress_capture.set()
                _flush_buffer()
                time.sleep(FSK_GUARD_GAP_SAMPLES / float(SAMPLE_RATE_HZ))
                pkt, part2 = responder.build_part2_fsk(dt_v_samples=dt_v)
                print(f"[VICTIM] Playing Part 2 BFSK packet (tag=0x{pkt.auth_tag:08X}, crc=0x{pkt.parity:04X})...")
                sd.play(part2, samplerate=SAMPLE_RATE_HZ, blocksize=2048, blocking=True)
                time.sleep(REVERB_COOLDOWN_S)  # 150 ms room reverberation cooldown
                _flush_buffer()
                suppress_capture.clear()
                print("[VICTIM] Two-part causal reply complete (mic buffer flushed after cooldown).")
                return 0

    print("[VICTIM] Timed out without detecting an incoming rescuer chirp.")
    return 1


def run_live_rescuer(args: argparse.Namespace) -> int:
    sd = _require_sounddevice()
    chirp = generate_chirp(sample_rate_hz=SAMPLE_RATE_HZ)
    total_s = max(2.2, args.listen_seconds)
    total_samples = int(round(total_s * SAMPLE_RATE_HZ))
    play_buf = np.zeros(total_samples, dtype=np.float32)
    tx_offset = int(0.100 * SAMPLE_RATE_HZ)
    _add_signal(play_buf, chirp, tx_offset, gain=0.90)

    print(f"[RESCUER] Playing outgoing chirp and recording {total_s:.1f} s at {SAMPLE_RATE_HZ} Hz...")
    rec = sd.playrec(
        play_buf,
        samplerate=SAMPLE_RATE_HZ,
        channels=1,
        dtype="float32",
        blocksize=2048,
        blocking=True,
    )
    mic = np.asarray(rec[:, 0], dtype=np.float32)

    result = analyze_causal_exchange(
        rescuer_mic=mic,
        key=RESPONDER_DEFAULT_KEY,
        chirp_template=chirp,
        sample_rate_hz=SAMPLE_RATE_HZ,
        d_offset_m=args.d_offset,
        tx_search_end=tx_offset + chirp.size,
    )
    print(f"[RESCUER] t_r_tx={result.t_r_tx}, t_r_rx={result.t_r_rx}, dt_v={result.dt_v_samples}")
    print(f"[RESCUER] sync_score={result.sync_score:.3f}, crc_valid={result.crc_valid}, auth_valid={result.auth_valid}")
    if not result.valid or result.distance_m is None:
        print(f"[RESCUER] FAIL: {result.error}")
        return 1

    print(f"[RESCUER] Estimated distance: {result.distance_m:.4f} m")
    if args.true_distance is not None:
        err = abs(result.distance_m - args.true_distance)
        print(f"[RESCUER] True distance     : {args.true_distance:.3f} m (error = {err:.4f} m)")
    return 0


def load_audio_mono_48k(path: str | Path, target_sr: int = SAMPLE_RATE_HZ) -> np.ndarray:
    """Load an audio file (WAV or M4A/other via ffmpeg) as 48 kHz mono float32 PCM."""
    from scipy.io import wavfile
    from scipy.signal import resample_poly

    audio_path = Path(path)
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    if audio_path.suffix.lower() != ".wav":
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg is None:
            raise RuntimeError(
                f"ffmpeg is required to convert '{audio_path.suffix}' files to 48 kHz mono WAV"
            )
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_wav = Path(tmp_dir) / "converted.wav"
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(audio_path),
                    "-ac",
                    "1",
                    "-ar",
                    str(target_sr),
                    "-f",
                    "wav",
                    str(tmp_wav),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            sr, data = wavfile.read(str(tmp_wav))
    else:
        sr, data = wavfile.read(str(audio_path))

    if data.dtype == np.uint8:
        samples = (data.astype(np.float32) - 128.0) / 128.0
    elif np.issubdtype(data.dtype, np.integer):
        max_val = float(np.iinfo(data.dtype).max)
        samples = data.astype(np.float32) / max_val
    else:
        samples = data.astype(np.float32)

    if samples.ndim == 2:
        samples = np.mean(samples, axis=1, dtype=np.float32)

    if sr != target_sr and samples.size > 0:
        g = math.gcd(int(sr), int(target_sr))
        up = int(target_sr) // g
        down = int(sr) // g
        samples = resample_poly(samples, up, down).astype(np.float32)

    return np.asarray(samples, dtype=np.float32)


def analyze_rescuer_wav(
    wav_path: str | Path,
    dt_v_fallback: int,
    offset_m: float = 0.0,
    key: bytes = RESPONDER_DEFAULT_KEY,
    sample_rate_hz: int = SAMPLE_RATE_HZ,
    peak_threshold: float = 0.35,
    lockout_samples: int = LOCKOUT_SAMPLES,
) -> dict[str, object]:
    """Analyze a rescuer recording to measure dt_r, decode BFSK dt_v (with fallback), and compute distance."""
    mic = load_audio_mono_48k(wav_path, target_sr=sample_rate_hz)
    chirp = generate_chirp(sample_rate_hz=sample_rate_hz)
    filtered = bandpass_filter(mic, sample_rate_hz=sample_rate_hz)

    tx_det = detect_earliest_peak(
        filtered,
        chirp,
        threshold=peak_threshold,
        lockout_samples=lockout_samples,
    )
    if tx_det.earliest_peak is None:
        raise RuntimeError("Could not detect rescuer outgoing chirp (t_r_tx)")
    t_r_tx = tx_det.earliest_peak.sample_index

    # Skip outgoing chirp duration when victim delay exceeds chirp length to avoid self-reverb lock
    blank = chirp.size if dt_v_fallback > chirp.size else lockout_samples
    rx_start = t_r_tx + blank
    if rx_start >= filtered.size:
        raise RuntimeError("Recording ended before victim reply chirp search window")

    rx_det = detect_earliest_peak(
        filtered[rx_start:],
        chirp,
        threshold=peak_threshold,
        lockout_samples=lockout_samples,
    )
    if rx_det.earliest_peak is None:
        raise RuntimeError("Could not detect victim reply chirp (t_r_rx)")
    t_r_rx = rx_start + rx_det.earliest_peak.sample_index
    dt_r = t_r_rx - t_r_tx

    # Attempt Part 2 BFSK decode after victim reply chirp; fall back to --dt-v
    fsk_start = min(filtered.size, t_r_rx + chirp.size)
    fsk_res = demodulate_bfsk(filtered[fsk_start:], sample_rate_hz=sample_rate_hz)
    dt_v_used = int(dt_v_fallback)
    dt_v_source = "--dt-v fallback"
    crc_valid = False
    auth_valid = False
    if fsk_res.valid and fsk_res.payload_bytes is not None:
        try:
            pkt = VictimPacket.from_bytes(fsk_res.payload_bytes)
            crc_valid = True
            auth_valid = pkt.verify_auth(key)
            if auth_valid:
                dt_v_used = pkt.dt_v
                dt_v_source = "BFSK"
        except PacketError:
            crc_valid = False

    distance_m = 171.5 * (dt_r - dt_v_used) / 48000.0 - offset_m
    return {
        "samples": int(mic.size),
        "t_r_tx": int(t_r_tx),
        "t_r_rx": int(t_r_rx),
        "dt_r": int(dt_r),
        "dt_v_used": int(dt_v_used),
        "dt_v_source": dt_v_source,
        "sync_score": float(fsk_res.sync_score),
        "crc_valid": crc_valid,
        "auth_valid": auth_valid,
        "offset_m": float(offset_m),
        "distance_m": float(distance_m),
    }


def run_analyze_rescuer_wav(args: argparse.Namespace) -> int:
    try:
        info = analyze_rescuer_wav(
            wav_path=args.analyze_rescuer_wav,
            dt_v_fallback=args.dt_v,
            offset_m=args.offset,
        )
    except Exception as exc:
        print(f"[ANALYZE] FAIL: {exc}", file=sys.stderr)
        return 1

    print("=== EchoBeacon Rescuer Recording Analysis ===")
    print(f"File              : {args.analyze_rescuer_wav}")
    print(f"Samples (48 kHz)  : {info['samples']}")
    print(f"Rescuer t_r_tx    : {info['t_r_tx']} ({info['t_r_tx'] / 48000.0 * 1000.0:.2f} ms)")
    print(f"Victim  t_r_rx    : {info['t_r_rx']} ({info['t_r_rx'] / 48000.0 * 1000.0:.2f} ms)")
    print(f"dt_r              : {info['dt_r']} samples ({info['dt_r'] / 48000.0 * 1000.0:.2f} ms)")
    print(
        f"BFSK decode       : sync_score={info['sync_score']:.3f}, "
        f"crc_valid={info['crc_valid']}, auth_valid={info['auth_valid']}"
    )
    print(
        f"dt_v used         : {info['dt_v_used']} samples "
        f"({info['dt_v_used'] / 48000.0 * 1000.0:.2f} ms, source: {info['dt_v_source']})"
    )
    print(f"Offset            : {info['offset_m']:.4f} m")
    print(f"distance_m = {info['distance_m']:.4f} m")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="EchoBeacon standalone two-device pure-acoustic ranging test CLI."
    )
    parser.add_argument(
        "--mode",
        choices=("offline-sim", "victim", "rescuer"),
        default=None,
        help="Operating mode: offline-sim, victim, or rescuer.",
    )
    parser.add_argument(
        "--true-distance",
        type=float,
        default=3.0,
        help="True distance in meters for offline-sim or rescuer error reporting (default: 3.0).",
    )
    parser.add_argument(
        "--jitter-ms",
        type=float,
        default=85.0,
        help="Simulated OS speaker playback latency in ms for offline-sim (default: 85.0).",
    )
    parser.add_argument(
        "--d-offset",
        type=float,
        default=DEFAULT_D_OFFSET_M,
        help="Hardware acoustic calibration offset in meters (default: 0.0).",
    )
    parser.add_argument(
        "--listen-seconds",
        type=float,
        default=5.0,
        help="Capture duration in seconds for live modes (default: 5.0).",
    )
    parser.add_argument(
        "--export-chirp-wav",
        type=str,
        default=None,
        help="Export the 150 ms 2-6 kHz chirp to a 48 kHz mono 16-bit WAV file (e.g. chirp_48k.wav).",
    )
    parser.add_argument(
        "--listen-only",
        action="store_true",
        help="Calibrate room noise floor for 2 s and monitor live RMS/SNR/NCC without transmitting.",
    )
    parser.add_argument(
        "--min-rms",
        type=float,
        default=DEFAULT_MIN_RMS,
        help=f"Minimum 2-6 kHz window RMS required to trigger (default: {DEFAULT_MIN_RMS}).",
    )
    parser.add_argument(
        "--min-snr-db",
        type=float,
        default=DEFAULT_MIN_SNR_DB,
        help=f"Minimum SNR in dB above room baseline required to trigger (default: {DEFAULT_MIN_SNR_DB}).",
    )
    parser.add_argument(
        "--min-ncc",
        type=float,
        default=DEFAULT_MIN_NCC,
        help=f"Minimum local normalized cross-correlation required to trigger (default: {DEFAULT_MIN_NCC}).",
    )
    parser.add_argument(
        "--analyze-rescuer-wav",
        type=str,
        default=None,
        help="Analyze a rescuer phone recording (WAV or M4A via ffmpeg) to estimate distance.",
    )
    parser.add_argument(
        "--dt-v",
        type=int,
        default=None,
        help="Victim turnaround sample count fallback for --analyze-rescuer-wav.",
    )
    parser.add_argument(
        "--offset",
        type=float,
        default=0.0,
        help="Calibration offset in meters subtracted from distance in --analyze-rescuer-wav (default: 0.0).",
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.analyze_rescuer_wav:
        if args.dt_v is None:
            parser.error("--dt-v is required when using --analyze-rescuer-wav")
        return run_analyze_rescuer_wav(args)

    if args.export_chirp_wav:
        out = export_chirp_wav(args.export_chirp_wav)
        print(f"Exported 48 kHz 150 ms 2-6 kHz chirp to {out}")
        if args.mode is None and not args.listen_only:
            return 0

    if args.listen_only:
        return run_listen_only(args)

    mode = args.mode or "offline-sim"
    if mode == "offline-sim":
        return run_offline_sim(args)
    if mode == "victim":
        return run_live_victim(args)
    if mode == "rescuer":
        return run_live_rescuer(args)

    parser.error(f"Unknown mode: {mode}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
