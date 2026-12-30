import argparse, csv, http.server, json, os, socket, socketserver, ssl, sys, threading, time
from dataclasses import dataclass
from typing import Optional

import numpy as np
import sounddevice as sd

try:
    import termios
except ImportError:
    termios = None

FS = 48000
SPEED_OF_SOUND = 343.0
DEFAULT_RING_SECONDS = 12.0
CHIRP_DURATION_S = 0.15
PRE_TX_GUARD_S = 0.15
POST_TX_CAPTURE_S = 2.00

BANDS = {
    "sweet":  {"f0": 3500.0, "f1": 6500.0, "b0": 4200.0, "b1": 5800.0},
    "clean":  {"f0": 5500.0, "f1": 9500.0, "b0": 6500.0, "b1": 8500.0},
    "legacy": {"f0": 2000.0, "f1": 6000.0, "b0": 3000.0, "b1": 4500.0},
}

# Preserve existing 5 historical CSV columns; append diagnostics for new rows.
CSV_COLUMNS = [
    "time", "band", "distance_m", "snr_db", "status",
    "self_ncc", "down_ncc", "self_index", "down_index", "n_self", "n_reply",
    "dt_laptop_ms", "dt_phone_ms", "raw_dist_m", "cal_offset_m",
    "overflow_count", "underflow_count", "callback_status",
    "play_req_mono", "play_done_mono", "result_state", "provisional",
]


@dataclass(frozen=True)
class PingResult:
    valid: bool
    distance_m: Optional[float]
    raw_distance_m: Optional[float]
    snr_db: float
    status: str
    result_state: str
    self_ncc: float
    down_ncc: float
    self_index: Optional[int]      # absolute monotonic sample index
    down_index: Optional[int]      # absolute monotonic sample index
    n_self: Optional[int]          # relative index inside analysis window
    n_reply: Optional[int]         # relative index inside analysis window
    dt_laptop_s: Optional[float]
    dt_phone_s: Optional[float]
    overflow_count: int = 0
    underflow_count: int = 0
    callback_status: str = ""
    play_req_mono: float = 0.0
    play_done_mono: float = 0.0
    provisional: bool = True       # Android emission time is JS-scheduled, not acoustically measured


def get_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "192.168.1.203"


def make_chirp(fs, f_start, f_end, dur=CHIRP_DURATION_S):
    t = np.arange(int(fs * dur)) / fs
    k = (f_end - f_start) / dur
    w = np.hanning(len(t))
    return (np.sin(2 * np.pi * (f_start * t + 0.5 * k * t**2)) * w).astype(np.float32)


def make_lock_chime(fs=FS):
    t1 = np.arange(int(fs * 0.065)) / fs
    t2 = np.arange(int(fs * 0.085)) / fs
    tone1 = 0.35 * np.sin(2 * np.pi * 880.0 * t1) * np.hanning(len(t1))
    tone2 = 0.35 * np.sin(2 * np.pi * 1320.0 * t2) * np.hanning(len(t2))
    return np.concatenate([tone1, tone2]).astype(np.float32)


class ContinuousRingCapture:
    """Continuously running sounddevice.InputStream backed by a thread-safe ring buffer.

    No FFT/Hilbert work, disk I/O, or printing occurs inside the audio callback.
    """

    def __init__(self, sample_rate=FS, blocksize=4096, ring_seconds=DEFAULT_RING_SECONDS):
        self.sample_rate = int(sample_rate)
        self.blocksize = int(blocksize)
        self.capacity = int(round(self.sample_rate * ring_seconds))
        self._buf = np.zeros(self.capacity, dtype=np.float32)
        self._lock = threading.Lock()
        self._stream: Optional[sd.InputStream] = None

        self._total_samples: int = 0
        self._callback_count: int = 0
        self._overflow_count: int = 0
        self._underflow_count: int = 0
        self._last_status: str = ""
        self._last_callback_mono: float = 0.0
        self._last_adc_time: float = 0.0
        self._running: bool = False

    def _callback(self, indata, frames, time_info, status):
        now_mono = time.monotonic()
        status_str = str(status) if status else ""
        samples = np.asarray(indata[:, 0], dtype=np.float32)
        n = samples.shape[0]

        with self._lock:
            if status_str:
                self._last_status = status_str
                low = status_str.lower()
                if "overflow" in low:
                    self._overflow_count += 1
                if "underflow" in low:
                    self._underflow_count += 1

            write_pos = self._total_samples % self.capacity
            if n >= self.capacity:
                # Extreme stall fallback: keep only the newest capacity samples
                self._buf[:] = samples[-self.capacity:]
            else:
                first = min(n, self.capacity - write_pos)
                self._buf[write_pos : write_pos + first] = samples[:first]
                rem = n - first
                if rem > 0:
                    self._buf[:rem] = samples[first:]

            self._total_samples += n
            self._callback_count += 1
            self._last_callback_mono = now_mono
            if time_info is not None:
                self._last_adc_time = float(getattr(time_info, "inputBufferAdcTime", 0.0) or 0.0)

    def start(self):
        if self._stream is not None:
            return
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=self.blocksize,
            callback=self._callback,
        )
        self._stream.start()
        self._running = True

    def stop(self):
        self._running = False
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def is_active(self) -> bool:
        return bool(self._running and self._stream is not None and self._stream.active)

    def snapshot(self) -> dict:
        with self._lock:
            now = time.monotonic()
            stale_age = (now - self._last_callback_mono) if self._last_callback_mono > 0 else float("inf")
            return {
                "active": self.is_active(),
                "total_samples": self._total_samples,
                "callback_count": self._callback_count,
                "overflow_count": self._overflow_count,
                "underflow_count": self._underflow_count,
                "last_status": self._last_status,
                "last_callback_mono": self._last_callback_mono,
                "last_adc_time": self._last_adc_time,
                "stale_age_s": stale_age,
            }

    def snapshot_position(self) -> tuple[int, float]:
        with self._lock:
            return self._total_samples, time.monotonic()

    def wait_for_sample(self, target_sample: int, timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if not self.is_active():
                return False
            with self._lock:
                if self._total_samples >= target_sample:
                    return True
            time.sleep(0.01)
        with self._lock:
            return self._total_samples >= target_sample

    def read_range(self, start_sample: int, end_sample: int) -> tuple[np.ndarray, bool, str]:
        """Thread-safe contiguous read for [start_sample, end_sample).

        Rejects stale/overwritten or insufficient buffered ranges explicitly.
        """
        if end_sample <= start_sample:
            return np.zeros(0, dtype=np.float32), False, "invalid_range"
        length = end_sample - start_sample
        with self._lock:
            total = self._total_samples
            oldest = max(0, total - self.capacity)
            if end_sample > total:
                return np.zeros(0, dtype=np.float32), False, f"insufficient_data(need={end_sample},have={total})"
            if start_sample < oldest:
                return np.zeros(0, dtype=np.float32), False, f"stale_overwritten(start={start_sample},oldest={oldest})"
            if length > self.capacity:
                return np.zeros(0, dtype=np.float32), False, "exceeds_ring_capacity"

            out = np.empty(length, dtype=np.float32)
            read_pos = start_sample % self.capacity
            first = min(length, self.capacity - read_pos)
            out[:first] = self._buf[read_pos : read_pos + first]
            rem = length - first
            if rem > 0:
                out[first:] = self._buf[:rem]
            return out, True, "ok"


class AsyncPlayer:
    """Persistent non-blocking OutputStream player that prevents cutoffs and overlapping chirps.

    Keeping a single OutputStream open prevents PortAudio/PipeWire from closing the stream
    before pre-buffered samples (e.g., 7200 samples with blocksize=4096) reach the speaker.
    """

    def __init__(self, sample_rate=FS, blocksize=4096):
        self.sample_rate = int(sample_rate)
        self.blocksize = int(blocksize)
        self._lock = threading.Lock()
        self._stream: Optional[sd.OutputStream] = None
        self._running = False

        self._active_wave: Optional[np.ndarray] = None
        self._write_pos: int = 0
        self._active_label: str = ""
        self._done_event = threading.Event()
        self._done_event.set()

        self._last_error: Optional[str] = None
        self._last_status: str = ""
        self._underflow_count: int = 0
        self._last_request_mono: float = 0.0
        self._last_first_write_mono: float = 0.0
        self._last_complete_mono: float = 0.0
        self._last_samples_written: int = 0
        self._last_expected_samples: int = 0

    def _callback(self, outdata, frames, time_info, status):
        now_mono = time.monotonic()
        status_str = str(status) if status else ""
        with self._lock:
            if status_str:
                self._last_status = status_str
                if "underflow" in status_str.lower():
                    self._underflow_count += 1

            wave = self._active_wave
            if wave is None:
                outdata.fill(0.0)
                return

            if self._write_pos == 0:
                self._last_first_write_mono = now_mono

            end = min(wave.size, self._write_pos + frames)
            n = end - self._write_pos
            if n > 0:
                outdata[:n, 0] = wave[self._write_pos:end]
                if n < frames:
                    outdata[n:, 0] = 0.0
                self._write_pos = end
                self._last_samples_written = end
            else:
                outdata.fill(0.0)

            if self._write_pos >= wave.size:
                self._active_wave = None
                self._last_complete_mono = now_mono
                self._done_event.set()

    def start(self):
        if self._stream is not None:
            return
        self._stream = sd.OutputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            blocksize=self.blocksize,
            callback=self._callback,
        )
        self._stream.start()
        self._running = True

    def stop(self):
        self._running = False
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
            finally:
                stream.close()

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "active": bool(self._running and self._stream is not None and self._stream.active),
                "playing": self._active_wave is not None,
                "underflow_count": self._underflow_count,
                "last_status": self._last_status,
                "last_error": self._last_error,
                "last_samples_written": self._last_samples_written,
                "last_expected_samples": self._last_expected_samples,
                "last_request_mono": self._last_request_mono,
                "last_first_write_mono": self._last_first_write_mono,
                "last_complete_mono": self._last_complete_mono,
            }

    @property
    def is_playing(self) -> bool:
        with self._lock:
            return self._active_wave is not None

    def play_async(self, waveform: np.ndarray, label: str = "audio") -> tuple[bool, float, Optional[str]]:
        """Queue asynchronous playback onto the persistent OutputStream without blocking capture."""
        samples = np.asarray(waveform, dtype=np.float32)
        if samples.ndim != 1 or samples.size == 0:
            return False, time.monotonic(), f"empty_or_non1d_{label}"
        if float(np.max(np.abs(samples))) <= 1e-6:
            return False, time.monotonic(), f"silent_waveform_{label}"

        try:
            self.start()
        except Exception as exc:
            err = f"output_stream_start_failed: {type(exc).__name__}: {exc}"
            with self._lock:
                self._last_error = err
            return False, time.monotonic(), err

        # Append one blocksize of silence so the stream drains cleanly past the last sample
        padded = np.concatenate([samples, np.zeros(self.blocksize, dtype=np.float32)])

        with self._lock:
            if self._active_wave is not None:
                return False, time.monotonic(), f"overlap_blocked_{label}"
            req_mono = time.monotonic()
            self._active_wave = padded
            self._write_pos = 0
            self._active_label = label
            self._last_error = None
            self._last_request_mono = req_mono
            self._last_first_write_mono = 0.0
            self._last_complete_mono = 0.0
            self._last_samples_written = 0
            self._last_expected_samples = padded.size
            self._done_event.clear()
        return True, req_mono, None

    def wait_done(self, timeout_s: float = 2.0) -> tuple[bool, float, Optional[str]]:
        finished = self._done_event.wait(timeout=timeout_s)
        with self._lock:
            if not finished:
                return False, time.monotonic(), "playback_timeout"
            if self._last_error is not None:
                return False, self._last_complete_mono, self._last_error
            if self._last_samples_written < self._last_expected_samples:
                return (
                    False,
                    self._last_complete_mono,
                    f"incomplete_write({self._last_samples_written}/{self._last_expected_samples})",
                )
            return True, self._last_complete_mono, None


def bandpass(x, fs, lo, hi):
    X = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / fs)
    return np.fft.irfft(X * ((freqs >= lo) & (freqs <= hi)), n=len(x))


def ncc_series(sig, tpl):
    """Linear (non-circular) normalized cross-correlation bounded safely in [-1, 1]."""
    sig64 = np.asarray(sig, dtype=np.float64)
    tpl64 = np.asarray(tpl, dtype=np.float64)
    n_sig = len(sig64)
    n_tpl = len(tpl64)
    if n_sig < n_tpl or n_tpl == 0:
        return np.zeros(0, dtype=np.float64)

    # Zero-pad to next power of 2 >= n_sig + n_tpl to prevent circular wrap-around
    n_fft = 1 << int(np.ceil(np.log2(n_sig + n_tpl - 1)))
    corr = np.fft.irfft(
        np.fft.rfft(sig64, n=n_fft) * np.conj(np.fft.rfft(tpl64, n=n_fft)),
        n=n_fft,
    )
    valid = n_sig - n_tpl + 1
    tpl_norm = float(np.linalg.norm(tpl64)) + 1e-12
    csum = np.concatenate(([0.0], np.cumsum(sig64 * sig64)))
    win_energy = np.maximum(csum[n_tpl : n_tpl + valid] - csum[:valid], 0.0)
    # Floor denominator to avoid silent-region division explosions (> 1.0)
    rms_floor = max(1e-6, 0.01 * float(np.sqrt(np.mean(sig64 * sig64))))
    energy_floor = n_tpl * (rms_floor * rms_floor)
    win_norm = np.sqrt(np.maximum(win_energy, energy_floor))
    return np.clip(corr[:valid] / (win_norm * tpl_norm), -1.0, 1.0)


def envelope_ncc_series(sig, tpl):
    """Phase-invariant analytic envelope of linear NCC in [0, 1]."""
    ncc = ncc_series(sig, tpl)
    if ncc.size == 0:
        return ncc
    try:
        from scipy.signal import hilbert
        return np.clip(np.abs(hilbert(ncc)), 0.0, 1.0)
    except Exception:
        return np.abs(ncc)


def crc8(hi, lo):
    c = 0
    for b in (hi, lo):
        c ^= b
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if (c & 0x80) else (c << 1) & 0xFF
    return c


def detect_self_chirp(filt: np.ndarray, up_tpl: np.ndarray, s_lo: int, s_hi: int, threshold: float = 0.35):
    """Dedicated self-chirp detection using zero-padded FFT NCC + Hilbert envelope.

    Uses earliest-peak locking inside the bounded window [s_lo, s_hi] so delayed
    wall reflections of the laptop's own chirp do not displace n_self.
    """
    ncc_up = envelope_ncc_series(filt, up_tpl)
    if ncc_up.size == 0:
        return None, 0.0, ncc_up
    lo = max(0, int(s_lo))
    hi = min(len(ncc_up), int(s_hi))
    if hi <= lo:
        return None, 0.0, ncc_up

    window = ncc_up[lo:hi]
    above = np.where(window >= threshold)[0]
    if len(above) > 0:
        first = int(above[0])
        # Refine tightly (5 ms = 240 samples) so a delayed wall reflection cannot pull n_self late
        win_end = min(len(window), first + int(0.005 * FS))
        n_self = lo + first + int(np.argmax(window[first:win_end]))
    else:
        n_self = lo + int(np.argmax(window))
    return n_self, float(ncc_up[n_self]), ncc_up


def detect_reply_chirp(filt: np.ndarray, down_tpl: np.ndarray, r_lo: int, r_hi: int, lock_thresh: float = 0.24):
    """Dedicated reply Down-Chirp detection using earliest-peak Hilbert-envelope NCC."""
    ncc_down = envelope_ncc_series(filt, down_tpl)
    if ncc_down.size == 0:
        return None, 0.0, ncc_down
    lo = max(0, int(r_lo))
    hi = min(len(ncc_down), int(r_hi))
    if hi <= lo:
        return None, 0.0, ncc_down

    window = ncc_down[lo:hi]
    above = np.where(window > lock_thresh)[0]
    if len(above) > 0:
        first = int(above[0])
        # Refine tightly (5 ms = 240 samples) to lock onto direct path over delayed wall reflections
        win_end = min(len(window), first + int(0.005 * FS))
        n_reply = lo + first + int(np.argmax(window[first:win_end]))
    else:
        n_reply = lo + int(np.argmax(window))
    return n_reply, float(ncc_down[n_reply]), ncc_down


def analyze_capture_window(
    rec: np.ndarray,
    start_abs_index: int,
    cfg: dict,
    up_tpl: np.ndarray,
    down_tpl: np.ndarray,
    cal_offset_m: float = 0.0,
    self_search_lo: int = 0,
    self_search_hi: Optional[int] = None,
    noise_end: Optional[int] = None,
    overflow_count: int = 0,
    underflow_count: int = 0,
    callback_status: str = "",
    play_req_mono: float = 0.0,
    play_done_mono: float = 0.0,
    check_wrong_band: bool = True,
) -> PingResult:
    """Analyze a contiguous captured slice strictly using sample indices and preserved DSP."""
    if rec.size < max(len(up_tpl), len(down_tpl)) + 16:
        return PingResult(
            False, None, None, -120.0, "Capture buffer too short", "capture_invalid",
            0.0, 0.0, None, None, None, None, None, None,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )

    filt = bandpass(rec, FS, cfg["f0"] - 400, cfg["f1"] + 400)
    n_end = int(noise_end) if noise_end is not None else min(len(filt), int(0.12 * FS))
    noise_seg = filt[: max(1, n_end)]
    noise_rms = float(np.sqrt(np.mean(noise_seg ** 2))) + 1e-12

    s_hi = int(self_search_hi) if self_search_hi is not None else min(len(filt), int(0.65 * FS))
    n_self, self_ncc, ncc_up = detect_self_chirp(filt, up_tpl, self_search_lo, s_hi, threshold=0.35)
    if n_self is None or self_ncc < 0.25:
        return PingResult(
            False, None, None, -120.0,
            f"Self-chirp not detected (self_ncc={self_ncc:.2f})", "self_chirp_not_found",
            self_ncc, 0.0, None, None, n_self, None, None, None,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )
    self_abs = start_abs_index + n_self

    r_lo = n_self + len(up_tpl) + int(0.05 * FS)
    r_hi = min(len(filt) - len(down_tpl) + 1, n_self + int(1.15 * FS))
    n_reply, reply_ncc, ncc_down = detect_reply_chirp(filt, down_tpl, r_lo, r_hi, lock_thresh=0.24)
    if n_reply is None:
        return PingResult(
            False, None, None, -120.0,
            f"Reply search window empty (self={n_self/FS*1000:.0f}ms[{self_ncc:.2f}])", "capture_invalid",
            self_ncc, 0.0, self_abs, None, n_self, None, None, None,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )
    reply_abs = start_abs_index + n_reply
    reply_sig = filt[n_reply : n_reply + len(down_tpl)]
    snr_db = float(20.0 * np.log10((np.sqrt(np.mean(reply_sig ** 2)) + 1e-12) / noise_rms))
    xrun_tag = f", ovf={overflow_count}" if overflow_count else ""

    if reply_ncc < 0.20:
        t_ms = (n_reply - n_self) / FS * 1000.0
        # Measure max window SNR across the entire reply search region to separate
        # genuine low-energy misses from high-energy correlation failures (wrong wave / dropout / echo).
        search_seg = filt[r_lo : min(len(filt), r_hi + len(down_tpl))]
        win_len = len(down_tpl)
        if len(search_seg) >= win_len:
            step = max(1, win_len // 4)
            max_rms = max(
                float(np.sqrt(np.mean(search_seg[i : i + win_len] ** 2)))
                for i in range(0, len(search_seg) - win_len + 1, step)
            )
            region_snr_db = float(20.0 * np.log10((max_rms + 1e-12) / noise_rms))
        else:
            region_snr_db = snr_db
        snr_db = max(snr_db, region_snr_db)

        up_echo = float(np.max(ncc_up[r_lo : min(len(ncc_up), r_hi)])) if r_lo < len(ncc_up) else 0.0
        hint = f", up_echo={up_echo:.2f}" if up_echo > 0.30 else ""
        if check_wrong_band:
            for bname, bcfg in BANDS.items():
                if bcfg["f0"] == cfg["f0"] and bcfg["f1"] == cfg["f1"]:
                    continue
                b_filt = bandpass(rec, FS, bcfg["f0"] - 400, bcfg["f1"] + 400)
                b_down = make_chirp(FS, bcfg["f1"], bcfg["f0"], CHIRP_DURATION_S)
                b_ncc = envelope_ncc_series(b_filt, b_down)
                if r_lo < len(b_ncc):
                    b_peak = float(np.max(b_ncc[r_lo : min(len(b_ncc), r_hi)]))
                    if b_peak > 0.25:
                        hint += f", WRONG_BAND={bname}({b_peak:.2f})"
                        break
        state = "low_energy_or_no_reply" if snr_db < 6.0 else "correlation_failure"
        return PingResult(
            False, None, None, snr_db,
            f"No reply chirp heard ({state}: down_ncc={reply_ncc:.2f}, t={t_ms:.0f}ms, self={n_self/FS*1000:.0f}ms[{self_ncc:.2f}]{xrun_tag}{hint})",
            state, self_ncc, reply_ncc, self_abs, reply_abs, n_self, n_reply, None, None,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )

    bit_n = int(0.035 * FS)
    guard = int(0.20 * bit_n)
    core_n = bit_n - 2 * guard
    pkt_start = n_reply + len(down_tpl) + int(0.03 * FS)
    if pkt_start + 26 * bit_n >= len(rec):
        return PingResult(
            False, None, None, snr_db,
            f"Packet truncated (down_ncc={reply_ncc:.2f}, self={n_self/FS*1000:.0f}ms[{self_ncc:.2f}]{xrun_tag})",
            "packet_truncated", self_ncc, reply_ncc, self_abs, reply_abs, n_self, n_reply, None, None,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )

    freqs = np.fft.rfftfreq(core_n, 1 / FS)
    i0 = int(np.argmin(np.abs(freqs - cfg["b0"])))
    i1 = int(np.argmin(np.abs(freqs - cfg["b1"])))
    bits = []
    for b in range(26):
        s0 = pkt_start + b * bit_n + guard
        seg = rec[s0 : s0 + core_n]
        spec = np.abs(np.fft.rfft(seg * np.hanning(core_n)))
        bits.append(1 if spec[i1] > spec[i0] else 0)

    val = 0
    for bit in bits[2:18]:
        val = (val << 1) | bit
    rx_crc = 0
    for bit in bits[18:26]:
        rx_crc = (rx_crc << 1) | bit
    hi, lo = (val >> 8) & 0xFF, val & 0xFF
    if bits[:2] != [1, 0] or crc8(hi, lo) != rx_crc:
        return PingResult(
            False, None, None, snr_db,
            f"CRC fail (down_ncc={reply_ncc:.2f}, self={n_self/FS*1000:.0f}ms[{self_ncc:.2f}]{xrun_tag}, bits={bits[:2]}, crc={rx_crc} vs {crc8(hi,lo)})",
            "crc_failure", self_ncc, reply_ncc, self_abs, reply_abs, n_self, n_reply, None, None,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )

    # Note: dt_phone is currently JS-scheduled Web Audio delay, not acoustically measured emission time.
    dt_phone = val / 10000.0
    dt_laptop = (n_reply - n_self) / FS
    corrected_rtt = dt_laptop - dt_phone
    raw_dist = 0.5 * SPEED_OF_SOUND * corrected_rtt
    dist_m = raw_dist - cal_offset_m

    # Reject physically invalid/outlier distances without hiding raw values.
    if not np.isfinite(raw_dist) or raw_dist < 0.0 or raw_dist > 250.0:
        return PingResult(
            False, None, raw_dist, snr_db,
            f"Outlier rejected (raw={raw_dist:.2f}m, down_ncc={reply_ncc:.2f}, dt_lap={dt_laptop*1000:.1f}ms, dt_phone={dt_phone*1000:.1f}ms{xrun_tag})",
            "outlier_rejected", self_ncc, reply_ncc, self_abs, reply_abs, n_self, n_reply, dt_laptop, dt_phone,
            overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
        )

    return PingResult(
        True, dist_m, raw_dist, snr_db,
        f"OK [PROVISIONAL] (raw={raw_dist:.2f}m, down_ncc={reply_ncc:.2f}, self={n_self/FS*1000:.0f}ms[{self_ncc:.2f}]{xrun_tag}, dt_lap={dt_laptop*1000:.1f}ms, dt_phone={dt_phone*1000:.1f}ms)",
        "locked_provisional", self_ncc, reply_ncc, self_abs, reply_abs, n_self, n_reply, dt_laptop, dt_phone,
        overflow_count, underflow_count, callback_status, play_req_mono, play_done_mono,
    )


def build_html(cfg):
    cfg_json = json.dumps(cfg)
    return f"""<!doctype html><html><body style="font-family:sans-serif;padding:24px;background:#111;color:#eee">
<h2>EchoBeacon Phone Responder</h2>
<p>Listen Up-Chirp: {int(cfg['f0'])}&rarr;{int(cfg['f1'])} Hz | Reply Down-Chirp: {int(cfg['f1'])}&rarr;{int(cfg['f0'])} Hz</p>
<button id="btn" style="font-size:20px;padding:16px 28px;border-radius:10px">Start Responder</button>
<div id="meter" style="margin-top:14px;font-size:16px;color:#ff0">Peak NCC: -- (trigger &gt; 0.22)</div>
<pre id="log" style="margin-top:14px;font-size:15px;color:#7f7"></pre>
<script>
const CFG = {cfg_json};
const log = m => document.getElementById('log').textContent = m + '\\n' + document.getElementById('log').textContent;
const meter = m => document.getElementById('meter').textContent = m;

function makeChirp(fs, fStart, fEnd, dur=0.15) {{
  const n = Math.floor(fs * dur), out = new Float32Array(n), k = (fEnd - fStart) / dur;
  for (let i = 0; i < n; i++) {{
    const t = i / fs, w = 0.5 * (1 - Math.cos(2 * Math.PI * i / (n - 1)));
    out[i] = Math.sin(2 * Math.PI * (fStart * t + 0.5 * k * t * t)) * w;
  }}
  return out;
}}

function crc8(hi, lo) {{
  let c = 0;
  for (const b of [hi, lo]) {{
    c ^= b;
    for (let i = 0; i < 8; i++) c = (c & 0x80) ? ((c << 1) ^ 0x07) & 0xff : (c << 1) & 0xff;
  }}
  return c;
}}

function buildReply(fs, dtSec) {{
  const downChirp = makeChirp(fs, CFG.f1, CFG.f0, 0.15);
  const gap = Math.floor(fs * 0.03);
  const bitN = Math.floor(fs * 0.035);
  const dtTenths = Math.max(0, Math.min(65535, Math.round(dtSec * 10000)));
  const hi = (dtTenths >> 8) & 0xff, lo = dtTenths & 0xff, crc = crc8(hi, lo);
  const bits = [1, 0];
  for (const byte of [hi, lo, crc]) for (let b = 7; b >= 0; b--) bits.push((byte >> b) & 1);
  const out = new Float32Array(downChirp.length + gap + bits.length * bitN);
  out.set(downChirp, 0);
  let pos = downChirp.length + gap;
  for (const bit of bits) {{
    const f = bit ? CFG.b1 : CFG.b0;
    for (let i = 0; i < bitN; i++) {{
      const w = 0.5 * (1 - Math.cos(2 * Math.PI * i / (bitN - 1)));
      out[pos + i] = 0.90 * Math.sin(2 * Math.PI * f * (i / fs)) * w;
    }}
    pos += bitN;
  }}
  return out;
}}

let started = false;
document.getElementById('btn').onclick = async () => {{
  if (started) return;
  started = true;
  document.getElementById('btn').disabled = true;
  document.getElementById('btn').textContent = 'Responder Active';
  const ctx = new (window.AudioContext || window.webkitAudioContext)({{ sampleRate: 48000 }});
  await ctx.resume();
  const fs = ctx.sampleRate;
  const upTpl = makeChirp(fs, CFG.f0, CFG.f1, 0.15);
  const tplE = upTpl.reduce((s, v) => s + v * v, 0);
  const stream = await navigator.mediaDevices.getUserMedia({{
    audio: {{ echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 }}
  }});
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(2048, 1, 1);
  const ring = new Float32Array(upTpl.length * 3);
  const hpCut = Math.max(1500, CFG.f0 - 1000);
  const alpha = 1 / (1 + 2 * Math.PI * hpCut / fs);
  let prevX = 0, prevY = 0, filled = 0, cooldown = 0, meterPeak = 0, lastMeter = 0;
  log('Listening for Up-Chirp at ' + fs + ' Hz... Set volume ~90%.');

  proc.onaudioprocess = e => {{
    const raw = e.inputBuffer.getChannelData(0);
    const inp = new Float32Array(raw.length);
    for (let i = 0; i < raw.length; i++) {{
      const y = alpha * (prevY + raw[i] - prevX);
      prevX = raw[i]; prevY = y; inp[i] = y;
    }}
    ring.copyWithin(0, inp.length);
    ring.set(inp, ring.length - inp.length);
    filled = Math.min(ring.length, filled + inp.length);
    if (filled < upTpl.length * 2 || performance.now() < cooldown) return;

    let bestCorr = 0, bestIdx = -1;
    const startSearch = ring.length - inp.length - upTpl.length;
    for (let off = Math.max(0, startSearch); off <= ring.length - upTpl.length; off += 2) {{
      let dot = 0, sigE = 0;
      for (let j = 0; j < upTpl.length; j += 2) {{
        const v = ring[off + j];
        dot += v * upTpl[j];
        sigE += v * v;
      }}
      const ncc = dot / (Math.sqrt(sigE * tplE) + 1e-9);
      if (ncc > bestCorr) {{ bestCorr = ncc; bestIdx = off; }}
    }}

    if (bestCorr > meterPeak) meterPeak = bestCorr;
    const nowMs = performance.now();
    if (nowMs - lastMeter > 250) {{
      meter('Peak NCC: ' + meterPeak.toFixed(2) + ' (trigger > 0.22)');
      meterPeak = 0;
      lastMeter = nowMs;
    }}

    if (bestCorr > 0.22) {{
      cooldown = performance.now() + 2100;
      const samplesAgo = ring.length - bestIdx;
      const rxCtx = ctx.currentTime - (samplesAgo / fs);
      const txCtx = ctx.currentTime + 0.15;
      const dtPhone = txCtx - rxCtx;
      const wave = buildReply(fs, dtPhone);
      const abuf = ctx.createBuffer(1, wave.length, fs);
      abuf.copyToChannel(wave, 0);
      const player = ctx.createBufferSource();
      player.buffer = abuf;
      player.connect(ctx.destination);
      player.start(txCtx);
      log(`Up-Chirp locked (NCC=${{bestCorr.toFixed(2)}}) -> replied (dt=${{(dtPhone*1000).toFixed(1)}} ms)`);
    }}
  }};
  src.connect(proc);
  proc.connect(ctx.destination);
}};
</script></body></html>"""


def run_ping(
    capture: ContinuousRingCapture,
    player: AsyncPlayer,
    cfg: dict,
    up_tpl: np.ndarray,
    down_tpl: np.ndarray,
    cal_offset_m: float,
) -> PingResult:
    """Execute one non-blocking acoustic ping using the continuous capture ring buffer."""
    pre_snap = capture.snapshot()
    if not pre_snap["active"]:
        return PingResult(
            False, None, None, -120.0, "InputStream not active", "capture_invalid",
            0.0, 0.0, None, None, None, None, None, None,
            pre_snap["overflow_count"], pre_snap["underflow_count"], pre_snap["last_status"],
        )

    pre_samples = int(round(PRE_TX_GUARD_S * FS))
    # Wait briefly if the ring buffer hasn't accumulated the pre-TX noise window yet
    tx_ref_sample = max(pre_samples, pre_snap["total_samples"])
    if not capture.wait_for_sample(tx_ref_sample, timeout_s=0.5):
        return PingResult(
            False, None, None, -120.0, "Capture buffer stalled before TX", "capture_invalid",
            0.0, 0.0, None, None, None, None, None, None,
            pre_snap["overflow_count"], pre_snap["underflow_count"], pre_snap["last_status"],
        )

    start_abs = tx_ref_sample - pre_samples
    tx_wave = (0.90 * up_tpl).astype(np.float32)

    ok, play_req_mono, play_err = player.play_async(tx_wave, label="up-chirp")
    if not ok:
        return PingResult(
            False, None, None, -120.0, f"Playback error: {play_err}", "playback_error",
            0.0, 0.0, None, None, None, None, None, None,
            pre_snap["overflow_count"], pre_snap["underflow_count"], pre_snap["last_status"],
            play_req_mono, 0.0,
        )

    end_abs = tx_ref_sample + int(round((CHIRP_DURATION_S + POST_TX_CAPTURE_S) * FS))
    got_samples = capture.wait_for_sample(end_abs, timeout_s=3.5)
    play_ok, play_done_mono, play_done_err = player.wait_done(timeout_s=1.0)
    post_snap = capture.snapshot()

    ovf_delta = post_snap["overflow_count"] - pre_snap["overflow_count"]
    udf_delta = post_snap["underflow_count"] - pre_snap["underflow_count"]
    cb_status = post_snap["last_status"] if (ovf_delta or udf_delta) else ""

    if not play_ok:
        return PingResult(
            False, None, None, -120.0, f"Playback completion error: {play_done_err}", "playback_error",
            0.0, 0.0, None, None, None, None, None, None,
            ovf_delta, udf_delta, cb_status, play_req_mono, play_done_mono,
        )
    if not got_samples:
        return PingResult(
            False, None, None, -120.0, "Timed out waiting for post-TX samples", "capture_invalid",
            0.0, 0.0, None, None, None, None, None, None,
            ovf_delta, udf_delta, cb_status, play_req_mono, play_done_mono,
        )

    rec, read_ok, read_reason = capture.read_range(start_abs, end_abs)
    if not read_ok:
        return PingResult(
            False, None, None, -120.0, f"Ring buffer read failed: {read_reason}", "capture_invalid",
            0.0, 0.0, None, None, None, None, None, None,
            ovf_delta, udf_delta, cb_status, play_req_mono, play_done_mono,
        )

    # Search for self-chirp strictly from tx_ref_sample onward (never old residual samples)
    return analyze_capture_window(
        rec=rec,
        start_abs_index=start_abs,
        cfg=cfg,
        up_tpl=up_tpl,
        down_tpl=down_tpl,
        cal_offset_m=cal_offset_m,
        self_search_lo=max(0, pre_samples - int(0.02 * FS)),
        self_search_hi=pre_samples + int(0.60 * FS),
        noise_end=max(1, pre_samples - int(0.02 * FS)),
        overflow_count=ovf_delta,
        underflow_count=udf_delta,
        callback_status=cb_status,
        play_req_mono=play_req_mono,
        play_done_mono=play_done_mono,
    )


def run_capture_health_test(capture: ContinuousRingCapture, duration_s: float) -> int:
    """Test A: verify continuous capture runs steadily with no unexplained sample discontinuities."""
    print(f"[TEST A] Running continuous capture test for {duration_s:.1f} s at {FS} Hz...")
    s0 = capture.snapshot()
    t0 = time.monotonic()
    last_total = s0["total_samples"]
    last_t = t0
    discontinuities = 0

    while (time.monotonic() - t0) < duration_s:
        time.sleep(2.0)
        sn = capture.snapshot()
        now = time.monotonic()
        if not sn["active"]:
            print("[TEST A] FAIL: InputStream terminated unexpectedly!")
            return 1
        dt = now - last_t
        ds = sn["total_samples"] - last_total
        eff_fs = ds / dt if dt > 0 else 0.0
        if eff_fs < 0.85 * FS or eff_fs > 1.15 * FS:
            discontinuities += 1
        print(
            f"[TEST A] t={now - t0:5.1f}s | eff_fs={eff_fs:7.0f} Hz | "
            f"ovf={sn['overflow_count']} | udf={sn['underflow_count']} | status='{sn['last_status']}'"
        )
        last_total = sn["total_samples"]
        last_t = now

    sf = capture.snapshot()
    total_dt = time.monotonic() - t0
    avg_fs = (sf["total_samples"] - s0["total_samples"]) / total_dt if total_dt > 0 else 0.0
    print(
        f"[TEST A] DONE: avg_fs={avg_fs:.1f} Hz | discontinuities={discontinuities} | "
        f"ovf={sf['overflow_count'] - s0['overflow_count']} | udf={sf['underflow_count'] - s0['underflow_count']}"
    )
    return 0 if discontinuities == 0 else 1


def print_audio_device_info():
    """Print selected default input/output devices and sample rates for diagnostics."""
    try:
        in_dev = sd.query_devices(kind="input")
        out_dev = sd.query_devices(kind="output")
        print(
            f"[AUDIO] Input : #{in_dev.get('index')} '{in_dev.get('name')}' "
            f"(default_sr={in_dev.get('default_samplerate')}, ch_in={in_dev.get('max_input_channels')})"
        )
        print(
            f"[AUDIO] Output: #{out_dev.get('index')} '{out_dev.get('name')}' "
            f"(default_sr={out_dev.get('default_samplerate')}, ch_out={out_dev.get('max_output_channels')})"
        )
    except Exception as exc:
        print(f"[AUDIO] Device query failed: {type(exc).__name__}: {exc}")


def run_local_chirp_test(
    capture: ContinuousRingCapture,
    player: AsyncPlayer,
    cfg: dict,
    up_tpl: np.ndarray,
    down_tpl: np.ndarray,
    n_trials: int,
    min_self_ncc: float = 0.25,
) -> int:
    """Test B: genuine repeated local laptop chirp test with playback & threshold gating."""
    tx_wave = (0.90 * up_tpl).astype(np.float32)
    tx_peak = float(np.max(np.abs(tx_wave))) if tx_wave.size else 0.0
    tx_rms = float(np.sqrt(np.mean(tx_wave ** 2))) if tx_wave.size else 0.0
    print_audio_device_info()
    print(
        f"[TEST B] Running {n_trials} local chirp trials [{cfg['f0']:.0f}-{cfg['f1']:.0f} Hz] "
        f"| fs={FS} Hz | len={tx_wave.size} ({tx_wave.size/FS*1000:.1f} ms) "
        f"| peak={tx_peak:.3f} | rms={tx_rms:.3f} | min_self_ncc={min_self_ncc:.2f}"
    )
    if tx_wave.size == 0 or tx_peak < 0.05 or tx_rms < 0.01:
        print("[TEST B] FAIL: generated chirp waveform is empty or too quiet!")
        return 1

    print("[TEST B] You should HEAR a short high-pitched upward chirp on EVERY trial.")
    self_delays_ms = []
    self_nccs = []
    playback_failures = 0
    detection_failures = 0
    ovf_total = 0

    for i in range(1, n_trials + 1):
        ps0 = player.snapshot()
        res = run_ping(capture, player, cfg, up_tpl, down_tpl, cal_offset_m=0.0)
        ps1 = player.snapshot()
        ovf_total += res.overflow_count
        out_udf = ps1["underflow_count"] - ps0["underflow_count"]
        play_ms = (res.play_done_mono - res.play_req_mono) * 1000.0 if (res.play_done_mono > 0 and res.play_req_mono > 0) else 0.0

        # Separate playback failure from detection failure
        if res.result_state == "playback_error":
            playback_failures += 1
            print(f"[TEST B] #{i:02d}: PLAYBACK_FAIL ({res.status})")
            time.sleep(0.3)
            continue

        # Require genuine correlation above threshold (never count noise argmax!)
        is_detected = (
            res.result_state != "self_chirp_not_found"
            and res.n_self is not None
            and res.self_ncc >= min_self_ncc
        )
        if is_detected:
            delay_ms = (res.n_self - int(round(PRE_TX_GUARD_S * FS))) / FS * 1000.0
            self_delays_ms.append(delay_ms)
            self_nccs.append(res.self_ncc)
            print(
                f"[TEST B] #{i:02d}: DETECT | self_delay={delay_ms:6.2f} ms | self_ncc={res.self_ncc:.3f} "
                f"| play_ms={play_ms:5.1f} | written={ps1['last_samples_written']}/{ps1['last_expected_samples']} "
                f"| ovf={res.overflow_count} | out_udf={out_udf}"
            )
        else:
            detection_failures += 1
            print(
                f"[TEST B] #{i:02d}: MISS   | self_ncc={res.self_ncc:.3f} (< {min_self_ncc:.2f}) "
                f"| play_ms={play_ms:5.1f} | written={ps1['last_samples_written']}/{ps1['last_expected_samples']} "
                f"| ovf={res.overflow_count} | out_udf={out_udf} | state={res.result_state}"
            )
        time.sleep(0.3)

    if self_delays_ms:
        arr = np.asarray(self_delays_ms, dtype=np.float64)
        print(
            f"[TEST B] Summary: detected={len(arr)}/{n_trials} | det_fail={detection_failures} "
            f"| play_fail={playback_failures} | median_delay={np.median(arr):.2f} ms | std={np.std(arr):.2f} ms "
            f"| median_ncc={np.median(self_nccs):.3f} | ovf_total={ovf_total}"
        )
        return 0 if (len(arr) == n_trials and playback_failures == 0) else 1

    print(
        f"[TEST B] FAIL: detected=0/{n_trials} | det_fail={detection_failures} "
        f"| play_fail={playback_failures} | ovf_total={ovf_total}"
    )
    return 1


def _append_csv_row(writer, args, res: PingResult, dist_to_log: Optional[float], cal_offset: float):
    dist_str = f"{dist_to_log:.3f}" if dist_to_log is not None else ""
    raw_str = f"{res.raw_distance_m:.3f}" if res.raw_distance_m is not None else ""
    dt_lap_str = f"{res.dt_laptop_s * 1000.0:.2f}" if res.dt_laptop_s is not None else ""
    dt_phone_str = f"{res.dt_phone_s * 1000.0:.2f}" if res.dt_phone_s is not None else ""
    writer.writerow([
        time.strftime("%H:%M:%S"),
        args.band,
        dist_str,
        f"{res.snr_db:.1f}",
        res.status,
        f"{res.self_ncc:.4f}",
        f"{res.down_ncc:.4f}",
        res.self_index if res.self_index is not None else "",
        res.down_index if res.down_index is not None else "",
        res.n_self if res.n_self is not None else "",
        res.n_reply if res.n_reply is not None else "",
        dt_lap_str,
        dt_phone_str,
        raw_str,
        f"{cal_offset:.3f}",
        res.overflow_count,
        res.underflow_count,
        res.callback_status,
        f"{res.play_req_mono:.6f}",
        f"{res.play_done_mono:.6f}",
        res.result_state,
        int(res.provisional),
    ])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--band", choices=["sweet", "clean", "legacy"], default="clean")
    ap.add_argument("--cal", type=float, default=0.0)
    ap.add_argument("--blocksize", type=int, default=4096)
    ap.add_argument("--test-capture", type=float, default=0.0, help="Run continuous capture health test for N seconds.")
    ap.add_argument("--test-local-chirp", type=int, default=0, help="Run N local self-chirp stability trials.")
    args = ap.parse_args()

    cfg = BANDS[args.band]
    cal_offset = args.cal
    up_tpl = make_chirp(FS, cfg["f0"], cfg["f1"], CHIRP_DURATION_S)
    down_tpl = make_chirp(FS, cfg["f1"], cfg["f0"], CHIRP_DURATION_S)
    chime_wave = make_lock_chime(FS)

    capture = ContinuousRingCapture(sample_rate=FS, blocksize=args.blocksize)
    player = AsyncPlayer(sample_rate=FS, blocksize=args.blocksize)
    capture.start()
    player.start()
    time.sleep(0.25)  # allow streams to warm up before first command

    try:
        if args.test_capture > 0:
            print_audio_device_info()
            raise SystemExit(run_capture_health_test(capture, args.test_capture))
        if args.test_local_chirp > 0:
            raise SystemExit(run_local_chirp_test(capture, player, cfg, up_tpl, down_tpl, args.test_local_chirp))

        html = build_html(cfg).encode()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(html)
            def log_message(self, *a): pass

        httpd = socketserver.ThreadingTCPServer(("0.0.0.0", 8443), Handler)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain("cert.pem", "key.pem")
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        ip = get_ip()
        print(f"Responder server ready at https://{ip}:8443 [{args.band}: {int(cfg['f0'])}-{int(cfg['f1'])} Hz]")
        print(f"Continuous InputStream active (fs={FS} Hz, blocksize={args.blocksize}, ring={DEFAULT_RING_SECONDS:.0f}s)")
        print("Note: Distances are PROVISIONAL until Android acoustic emission timing is measured.")
        print("Reload the phone page if you switched --band or restarted the server.")
        print("Put phone at 1.0 m, type 'c' and press ENTER once to calibrate.\n")

        log_path = "lab_ranging_log.csv"
        log_exists = os.path.exists(log_path) and os.path.getsize(log_path) > 0
        with open(log_path, "a", newline="") as f:
            w = csv.writer(f)
            if not log_exists:
                w.writerow(CSV_COLUMNS)
            while True:
                if termios:
                    try:
                        termios.tcflush(sys.stdin, termios.TCIFLUSH)
                    except Exception:
                        pass
                cmd = input("Ready > ").strip().lower()
                print("  Pinging...")
                res = run_ping(capture, player, cfg, up_tpl, down_tpl, cal_offset)
                if res.valid and res.distance_m is not None and res.raw_distance_m is not None:
                    play_ok, _, play_err = player.play_async(chime_wave, label="chime")
                    if not play_ok:
                        print(f"  [warn] Lock chime skipped: {play_err}")
                    else:
                        player.wait_done(timeout_s=1.0)
                    dist_to_log = res.distance_m
                    if cmd.startswith("c"):
                        cal_offset = res.raw_distance_m - 1.0
                        dist_to_log = 1.0
                        print(f"  CALIBRATED at 1.00 m! (Provisional offset = {cal_offset:.2f} m)\n")
                    else:
                        print(f"  LOCKED! Distance: {res.distance_m:6.2f} m [PROVISIONAL]  |  Reply SNR: {res.snr_db:5.1f} dB  |  {res.status}\n")
                    _append_csv_row(w, args, res, dist_to_log, cal_offset)
                else:
                    print(f"  Lock missed          |  Reply SNR: {res.snr_db:5.1f} dB  |  {res.status}\n")
                    _append_csv_row(w, args, res, None, cal_offset)
                f.flush()
    finally:
        player.stop()
        capture.stop()


if __name__ == "__main__":
    main()
