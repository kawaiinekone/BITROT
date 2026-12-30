"""Unit tests for audio-band BFSK modem and pure-acoustic causal two-way ranging."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from app.config import (
    CHIRP_NUM_SAMPLES,
    FSK_GUARD_GAP_SAMPLES,
    FSK_PAYLOAD_BITS,
    FSK_PREAMBLE,
    FSK_SAMPLES_PER_BIT,
    FSK_SYNC_WORD,
    RESPONDER_DEFAULT_KEY,
    SAMPLE_RATE_HZ,
)
from app.dsp.fsk import (
    HEADER_WORD,
    demodulate_bfsk,
    modulate_bfsk,
)
from app.dsp.ranging import analyze_causal_exchange
from app.victim.packet import VictimPacket
from app.victim.responder import VictimResponder
from two_phone_test import detect_chirp_gated, export_chirp_wav, simulate_two_device_exchange


def test_bfsk_frame_length_and_constants() -> None:
    assert FSK_SAMPLES_PER_BIT == 480
    assert FSK_PREAMBLE == 0xAAAA
    assert FSK_SYNC_WORD == 0x2DD4
    assert HEADER_WORD == 0xAAAA2DD4
    assert FSK_PAYLOAD_BITS == 64

    pkt = VictimPacket.build(sample_gap=4080, key=RESPONDER_DEFAULT_KEY)
    wave_fsk = modulate_bfsk(pkt.to_bytes())
    assert wave_fsk.dtype == np.float32
    # 16-bit preamble + 16-bit sync + 64-bit payload = 96 bits * 480 samples
    assert wave_fsk.size == 96 * 480 == 46_080
    assert np.isclose(np.max(np.abs(wave_fsk)), 1.0, atol=1e-5)


def test_bfsk_roundtrip_with_offset_noise_and_reflection() -> None:
    rng = np.random.default_rng(7)
    pkt = VictimPacket.build(sample_gap=4123, key=RESPONDER_DEFAULT_KEY)
    payload = pkt.to_bytes()
    fsk = modulate_bfsk(payload)

    lead_in = 5_317  # non-multiple of bit length (480) to test arbitrary alignment
    tail = 2_000
    rx = rng.normal(0.0, 0.08, size=lead_in + fsk.size + tail).astype(np.float32)
    rx[lead_in : lead_in + fsk.size] += 0.85 * fsk
    # Attenuated wall reflection (+4 ms = 192 samples)
    refl = 192
    rx[lead_in + refl : lead_in + refl + fsk.size] += 0.25 * fsk

    res = demodulate_bfsk(rx)
    assert res.valid is True
    assert res.payload_bytes == payload
    assert res.sync_score > 0.70
    assert res.sync_sample is not None
    # With a +192-sample wall reflection, sync locks safely inside the 480-sample bit window
    assert abs(res.sync_sample - lead_in) < FSK_SAMPLES_PER_BIT // 2

    decoded = VictimPacket.from_bytes(res.payload_bytes)
    assert decoded.dt_v == 4123
    assert decoded.verify_auth(RESPONDER_DEFAULT_KEY) is True


def test_bfsk_rejects_short_or_silent_buffer() -> None:
    short_res = demodulate_bfsk(np.zeros(1000, dtype=np.float32))
    assert short_res.valid is False
    assert short_res.payload_bytes is None

    silent_res = demodulate_bfsk(np.zeros(60_000, dtype=np.float32))
    assert silent_res.valid is False
    assert silent_res.payload_bytes is None


def test_victim_causal_reply_waveform_structure() -> None:
    responder = VictimResponder(key=RESPONDER_DEFAULT_KEY)
    reply = responder.build_causal_reply(dt_v_samples=4080)

    assert reply.part1_chirp.size == CHIRP_NUM_SAMPLES == 7200
    assert reply.guard_gap.size == FSK_GUARD_GAP_SAMPLES == 3840
    assert np.all(reply.guard_gap == 0.0)
    assert reply.part2_fsk.size == 96 * 480 == 46_080
    assert reply.full_signal.size == 7200 + 3840 + 46_080
    assert reply.packet.dt_v == 4080
    assert reply.packet.verify_auth(RESPONDER_DEFAULT_KEY) is True


@pytest.mark.parametrize("true_distance_m", [1.5, 3.0, 6.0])
def test_causal_two_device_exchange_compensates_85ms_jitter(true_distance_m: float) -> None:
    result, meta = simulate_two_device_exchange(
        true_distance_m=true_distance_m,
        os_jitter_ms=85.0,
        noise_std=0.04,
        reflection_delay_ms=25.0,
        reflection_gain=1.35,
    )
    assert result.valid is True, f"Exchange failed: {result.error}"
    assert result.crc_valid is True
    assert result.auth_valid is True
    assert result.distance_m is not None
    assert abs(result.distance_m - true_distance_m) < 0.15
    assert result.dt_v_samples == meta["dt_v_measured"]


def test_causal_exchange_rejects_wrong_hmac_key() -> None:
    rng = np.random.default_rng(99)
    responder = VictimResponder(key=b"victim-secret-key-for-test-12345")
    reply = responder.build_causal_reply(dt_v_samples=4080)

    from app.dsp.ranging import samples_for_distance

    t_r_tx = 2400
    t_r_rx = t_r_tx + 4080 + samples_for_distance(3.0)
    total = t_r_rx + reply.full_signal.size + 4800
    mic = rng.normal(0.0, 0.01, size=total).astype(np.float32)
    mic[t_r_tx : t_r_tx + reply.part1_chirp.size] += reply.part1_chirp
    mic[t_r_rx : t_r_rx + reply.full_signal.size] += 0.8 * reply.full_signal

    res = analyze_causal_exchange(
        rescuer_mic=mic,
        key=b"wrong-rescuer-key-must-fail-0000",
        tx_search_end=t_r_tx + reply.part1_chirp.size,
    )
    assert res.crc_valid is True
    assert res.auth_valid is False
    assert res.valid is False
    assert res.distance_m is None


def test_export_chirp_wav(tmp_path: Path) -> None:
    wav_path = tmp_path / "chirp_48k.wav"
    out = export_chirp_wav(wav_path)
    assert out.exists()

    with wave.open(str(out), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == SAMPLE_RATE_HZ
        assert wf.getnframes() == CHIRP_NUM_SAMPLES


def test_gated_detector_rejects_hiss_and_key_click_accepts_chirp() -> None:
    from app.dsp.chirp import generate_chirp
    from app.dsp.filtering import bandpass_filter

    rng = np.random.default_rng(123)
    chirp = generate_chirp()
    ambient_rms = 0.005

    # 1. Quiet room hiss must be rejected (no false trigger from max-normalization)
    hiss = rng.normal(0.0, ambient_rms, size=24_000).astype(np.float32)
    hiss_det = detect_chirp_gated(bandpass_filter(hiss), chirp, ambient_rms=ambient_rms)
    assert hiss_det.detected is False

    # 2. Loud broadband keyboard click (short 2 ms transient) must be rejected by NCC
    click = rng.normal(0.0, ambient_rms, size=24_000).astype(np.float32)
    click[10_000 : 10_096] += 0.9 * rng.standard_normal(96).astype(np.float32)
    click_det = detect_chirp_gated(bandpass_filter(click), chirp, ambient_rms=ambient_rms)
    assert click_det.detected is False

    # 3. Genuine chirp well above ambient floor (SNR >= 6 dB) must be accepted
    real = rng.normal(0.0, ambient_rms, size=24_000).astype(np.float32)
    real[6_000 : 6_000 + chirp.size] += 0.25 * chirp
    real_det = detect_chirp_gated(bandpass_filter(real), chirp, ambient_rms=ambient_rms)
    assert real_det.detected is True
    assert real_det.snr_db is not None and real_det.snr_db >= 6.0
    assert real_det.ncc >= 0.25
    assert real_det.sample_index is not None
    assert abs(real_det.sample_index - 6_000) <= 5
