"""Thread-safe sounddevice wrapper with graceful fallback when audio is unavailable."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np

from app.config import (
    DEFAULT_D_OFFSET_M,
    RESPONDER_DEFAULT_KEY,
    SAMPLE_RATE_HZ,
)
from app.dsp.chirp import generate_chirp
from app.dsp.correlation import detect_earliest_peak
from app.dsp.filtering import bandpass_filter
from app.dsp.ranging import analyze_causal_exchange
from app.dsp.snr import estimate_snr_db
from app.models import OperatingMode, TelemetryPacket, Trend

PREFERRED_DEVICE_SUBSTRING = "sof-hda-dsp"
ACTIVE_PING_INTERVAL_S = 2.5
ACTIVE_RECORD_DURATION_S = 1.4
ACTIVE_BLOCKSIZE = 2048
ACTIVE_TX_LEAD_IN_S = 0.05
TREND_DEADBAND_M = 0.12

try:
    import sounddevice as sd  # type: ignore[import-untyped]
except Exception:
    sd = None


@dataclass(frozen=True)
class AudioDeviceInfo:
    index: int
    name: str
    max_input_channels: int
    max_output_channels: int
    default_samplerate: float


class LiveAudioWrapper:
    """Thread-safe wrapper around sounddevice preferring `sof-hda-dsp` if present.

    Gracefully reports unavailable without raising when PortAudio or audio devices
    are missing (e.g., headless CI or sandboxed environments).
    """

    def __init__(
        self,
        sample_rate_hz: int = SAMPLE_RATE_HZ,
        preferred_device: str = PREFERRED_DEVICE_SUBSTRING,
        d_offset_m: Optional[float] = None,
        ping_interval_s: float = ACTIVE_PING_INTERVAL_S,
        record_duration_s: float = ACTIVE_RECORD_DURATION_S,
        blocksize: int = ACTIVE_BLOCKSIZE,
        key: bytes = RESPONDER_DEFAULT_KEY,
        trend_deadband_m: float = TREND_DEADBAND_M,
    ) -> None:
        self.sample_rate_hz = sample_rate_hz
        self.preferred_device = preferred_device
        if d_offset_m is None:
            env_offset = os.environ.get("ECHOBEACON_D_OFFSET_M")
            self.d_offset_m = float(env_offset) if env_offset is not None else DEFAULT_D_OFFSET_M
        else:
            self.d_offset_m = float(d_offset_m)
        self.ping_interval_s = float(ping_interval_s)
        self.record_duration_s = float(record_duration_s)
        self.blocksize = int(blocksize)
        self.key = bytes(key)
        self.trend_deadband_m = float(trend_deadband_m)

        self._lock = threading.RLock()
        self._stream = None
        self._selected_device: Optional[AudioDeviceInfo] = None
        self._available: bool = False
        self._last_error: Optional[str] = None
        self._ring_buffer: Optional[np.ndarray] = None

        self._chirp_template = generate_chirp(sample_rate_hz=self.sample_rate_hz)
        self._stop_event = threading.Event()
        self._ranging_thread: Optional[threading.Thread] = None
        self._last_valid_distance_m: Optional[float] = None
        self._latest_telemetry: TelemetryPacket = self._empty_telemetry()
        self.probe_devices()

    @staticmethod
    def _empty_telemetry() -> TelemetryPacket:
        return TelemetryPacket(
            mode=OperatingMode.LIVE_AUDIO,
            victim_id=None,
            hmac_sha3_verified=False,
            distance_m=None,
            trend=Trend.UNKNOWN,
            bearing_deg=None,
            snr_db=None,
            corr_peaks=[],
        )

    @property
    def available(self) -> bool:
        with self._lock:
            return self._available

    @property
    def device_name(self) -> Optional[str]:
        with self._lock:
            return self._selected_device.name if self._selected_device else None

    @property
    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    def list_devices(self) -> list[AudioDeviceInfo]:
        if sd is None:
            return []
        try:
            raw_devices = sd.query_devices()
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            return []

        devices: list[AudioDeviceInfo] = []
        for idx, dev in enumerate(raw_devices):
            devices.append(
                AudioDeviceInfo(
                    index=idx,
                    name=str(dev.get("name", f"device-{idx}")),
                    max_input_channels=int(dev.get("max_input_channels", 0)),
                    max_output_channels=int(dev.get("max_output_channels", 0)),
                    default_samplerate=float(dev.get("default_samplerate", self.sample_rate_hz)),
                )
            )
        return devices

    def probe_devices(self) -> Optional[AudioDeviceInfo]:
        """Select `sof-hda-dsp` if available, else first input-capable OS device."""
        with self._lock:
            devices = self.list_devices()
            if not devices:
                self._selected_device = None
                self._available = False
                if sd is None:
                    self._last_error = "sounddevice/PortAudio not available"
                return None

            input_devices = [d for d in devices if d.max_input_channels > 0]
            if not input_devices:
                self._selected_device = None
                self._available = False
                self._last_error = "No audio input devices found"
                return None

            preferred = [
                d for d in input_devices if self.preferred_device.lower() in d.name.lower()
            ]
            chosen = preferred[0] if preferred else input_devices[0]
            self._selected_device = chosen
            self._available = True
            self._last_error = None
            return chosen

    def start_capture(self, blocksize: int = 1024) -> bool:
        """Start a non-blocking input stream if an audio device is available."""
        with self._lock:
            if not self._available or self._selected_device is None or sd is None:
                return False
            if self._stream is not None:
                return True

            self._ring_buffer = np.zeros(blocksize, dtype=np.float32)

            def _callback(indata, frames, time_info, status) -> None:  # noqa: ANN001
                with self._lock:
                    if indata is not None and indata.size > 0:
                        self._ring_buffer = np.asarray(indata[:, 0], dtype=np.float32).copy()

            try:
                self._stream = sd.InputStream(
                    device=self._selected_device.index,
                    channels=1,
                    samplerate=self.sample_rate_hz,
                    blocksize=blocksize,
                    dtype="float32",
                    callback=_callback,
                )
                self._stream.start()
                self._last_error = None
                return True
            except Exception as exc:
                self._stream = None
                self._last_error = str(exc)
                return False

    def read_latest(self) -> Optional[np.ndarray]:
        """Return a thread-safe copy of the most recently captured audio block."""
        with self._lock:
            if self._ring_buffer is None:
                return None
            return self._ring_buffer.copy()

    def stop_capture(self) -> None:
        with self._lock:
            stream = self._stream
            self._stream = None
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass

    @property
    def is_ranging_active(self) -> bool:
        with self._lock:
            return self._ranging_thread is not None and self._ranging_thread.is_alive()

    def get_latest_telemetry(self) -> TelemetryPacket:
        """Return a thread-safe snapshot of the most recent LIVE_AUDIO telemetry packet."""
        with self._lock:
            return self._latest_telemetry.model_copy(deep=True)

    def _compute_trend(self, distance_m: Optional[float]) -> Trend:
        if distance_m is None:
            return Trend.UNKNOWN
        prev = self._last_valid_distance_m
        self._last_valid_distance_m = distance_m
        if prev is None:
            return Trend.UNKNOWN
        delta = distance_m - prev
        if delta < -self.trend_deadband_m:
            return Trend.CLOSER
        if delta > self.trend_deadband_m:
            return Trend.FARTHER
        return Trend.STABLE

    def process_recording(self, raw: np.ndarray) -> TelemetryPacket:
        """Analyze a continuous 48 kHz recording buffer and update live telemetry state."""
        sig = np.asarray(raw, dtype=np.float32).reshape(-1)
        if sig.size == 0:
            pkt = self._empty_telemetry()
            with self._lock:
                self._latest_telemetry = pkt
            return pkt

        filtered = bandpass_filter(sig, sample_rate_hz=self.sample_rate_hz)
        snr_db = estimate_snr_db(filtered)
        corr = detect_earliest_peak(filtered, self._chirp_template)

        result = analyze_causal_exchange(
            sig,
            key=self.key,
            chirp_template=self._chirp_template,
            sample_rate_hz=self.sample_rate_hz,
            d_offset_m=self.d_offset_m,
        )

        with self._lock:
            if result.valid and result.distance_m is not None:
                trend = self._compute_trend(result.distance_m)
                pkt = TelemetryPacket(
                    mode=OperatingMode.LIVE_AUDIO,
                    victim_id="LIVE-ACOUSTIC",
                    hmac_sha3_verified=bool(result.auth_valid),
                    distance_m=round(float(result.distance_m), 3),
                    trend=trend,
                    bearing_deg=None,
                    snr_db=round(snr_db, 2) if snr_db is not None else None,
                    corr_peaks=corr.peak_scores,
                )
            else:
                pkt = TelemetryPacket(
                    mode=OperatingMode.LIVE_AUDIO,
                    victim_id=None,
                    hmac_sha3_verified=False,
                    distance_m=None,
                    trend=Trend.UNKNOWN,
                    bearing_deg=None,
                    snr_db=round(snr_db, 2) if snr_db is not None else None,
                    corr_peaks=corr.peak_scores,
                )
            self._latest_telemetry = pkt
            return pkt

    def run_ping_cycle(self) -> TelemetryPacket:
        """Play the 48 kHz rescuer chirp, record 1.4 s continuously, and run causal ranging."""
        with self._lock:
            if not self._available or self._selected_device is None or sd is None:
                pkt = self._empty_telemetry()
                self._latest_telemetry = pkt
                return pkt
            device_idx = self._selected_device.index
            can_output = self._selected_device.max_output_channels > 0

        n_samples = int(round(self.record_duration_s * self.sample_rate_hz))
        try:
            recording = sd.rec(
                n_samples,
                samplerate=self.sample_rate_hz,
                channels=1,
                dtype="float32",
                blocksize=self.blocksize,
                device=device_idx,
                blocking=False,
            )
            if ACTIVE_TX_LEAD_IN_S > 0.0:
                if self._stop_event.wait(ACTIVE_TX_LEAD_IN_S):
                    sd.stop()
                    return self.get_latest_telemetry()
            sd.play(
                self._chirp_template,
                samplerate=self.sample_rate_hz,
                blocksize=self.blocksize,
                device=device_idx if can_output else None,
                blocking=False,
            )
            sd.wait()
            raw = np.asarray(recording[:, 0], dtype=np.float32)
            with self._lock:
                self._last_error = None
            return self.process_recording(raw)
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
                pkt = self._empty_telemetry()
                self._latest_telemetry = pkt
                return pkt

    def _active_ranging_loop(self) -> None:
        while not self._stop_event.is_set():
            cycle_start = time.monotonic()
            self.run_ping_cycle()
            elapsed = time.monotonic() - cycle_start
            wait_s = max(0.0, self.ping_interval_s - elapsed)
            if self._stop_event.wait(timeout=wait_s):
                break

    def start_active_ranging(self) -> bool:
        """Start periodic active acoustic ranging cycles (every `ping_interval_s` seconds)."""
        with self._lock:
            self.stop_capture()
            if self._ranging_thread is not None and self._ranging_thread.is_alive():
                return True
            if not self._available or self._selected_device is None or sd is None:
                self._latest_telemetry = self._empty_telemetry()
                return False
            self._stop_event.clear()
            self._last_valid_distance_m = None
            thread = threading.Thread(
                target=self._active_ranging_loop,
                name="echobeacon-live-ranging",
                daemon=True,
            )
            self._ranging_thread = thread
            thread.start()
            return True

    def stop_active_ranging(self) -> None:
        """Stop the periodic active ranging loop and any passive capture stream."""
        self._stop_event.set()
        with self._lock:
            thread = self._ranging_thread
            self._ranging_thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        if sd is not None:
            try:
                sd.stop()
            except Exception:
                pass
        self.stop_capture()
