"""Duty-cycled async victim responder (200 ms listen / 800 ms sleep)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Optional

import numpy as np

from app.config import (
    DEFAULT_PEAK_THRESHOLD,
    FSK_GUARD_GAP_SAMPLES,
    LOCKOUT_SAMPLES,
    RESPONDER_DEFAULT_KEY,
    RESPONDER_LISTEN_S,
    RESPONDER_SLEEP_S,
    SAMPLE_RATE_HZ,
)
from app.dsp.chirp import generate_chirp
from app.dsp.correlation import detect_earliest_peak
from app.dsp.filtering import bandpass_filter
from app.dsp.fsk import modulate_bfsk
from app.victim.packet import VictimPacket


@dataclass(frozen=True)
class VictimReplyWaveform:
    """Two-part causal acoustic reply: [Part 1 chirp | 80 ms guard gap | Part 2 BFSK]."""

    part1_chirp: np.ndarray
    guard_gap: np.ndarray
    part2_fsk: np.ndarray
    packet: VictimPacket
    dt_v_samples: int
    full_signal: np.ndarray


class ResponderState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    SLEEPING = "SLEEPING"


class VictimResponder:
    """Async duty-cycled responder shared between port 8000 and port 5000 servers."""

    def __init__(
        self,
        key: bytes = RESPONDER_DEFAULT_KEY,
        listen_s: float = RESPONDER_LISTEN_S,
        sleep_s: float = RESPONDER_SLEEP_S,
        on_state_change: Optional[Callable[[ResponderState], None]] = None,
    ) -> None:
        if listen_s <= 0 or sleep_s < 0:
            raise ValueError("listen_s must be > 0 and sleep_s must be >= 0")
        self._key = bytes(key)
        self._listen_s = listen_s
        self._sleep_s = sleep_s
        self._on_state_change = on_state_change

        self._active: bool = False
        self._state: ResponderState = ResponderState.IDLE
        self._task: Optional[asyncio.Task[None]] = None
        self._cycles_completed: int = 0
        self._last_packet: Optional[VictimPacket] = None

    @property
    def active(self) -> bool:
        return self._active

    @property
    def state(self) -> ResponderState:
        return self._state

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def cycles_completed(self) -> int:
        return self._cycles_completed

    @property
    def last_packet(self) -> Optional[VictimPacket]:
        return self._last_packet

    @property
    def listen_s(self) -> float:
        return self._listen_s

    @property
    def sleep_s(self) -> float:
        return self._sleep_s

    def _set_state(self, new_state: ResponderState) -> None:
        self._state = new_state
        if self._on_state_change is not None:
            self._on_state_change(new_state)

    def build_response_packet(self, sample_gap: int, nonce: bytes = b"") -> VictimPacket:
        pkt = VictimPacket.build(sample_gap=sample_gap, key=self._key, nonce=nonce)
        self._last_packet = pkt
        return pkt

    def generate_part1_chirp(self, sample_rate_hz: int = SAMPLE_RATE_HZ) -> np.ndarray:
        """Return Part 1 of the causal reply: deterministic 150 ms 2-6 kHz anchor chirp."""
        return generate_chirp(sample_rate_hz=sample_rate_hz)

    def measure_dt_v(
        self,
        mic_buffer: np.ndarray,
        t_v_rx: int,
        chirp_template: Optional[np.ndarray] = None,
        sample_rate_hz: int = SAMPLE_RATE_HZ,
        blank_samples: int = LOCKOUT_SAMPLES,
        threshold: float = DEFAULT_PEAK_THRESHOLD,
        lockout_samples: int = LOCKOUT_SAMPLES,
    ) -> tuple[int, int]:
        """Measure exact turnaround `dt_v = t_v_self - t_v_rx` from victim's continuous mic buffer.

        Searches strictly after `t_v_rx + blank_samples` to locate the earliest correlation
        peak of the victim's own Part 1 reply chirp leaving its speaker.
        """
        tpl = chirp_template if chirp_template is not None else self.generate_part1_chirp(sample_rate_hz)
        search_start = int(t_v_rx) + max(0, int(blank_samples))
        if search_start >= mic_buffer.size:
            raise ValueError("mic_buffer ends before self-chirp search window")

        filtered = bandpass_filter(mic_buffer[search_start:], sample_rate_hz=sample_rate_hz)
        corr = detect_earliest_peak(
            filtered,
            tpl,
            threshold=threshold,
            lockout_samples=lockout_samples,
        )
        if corr.earliest_peak is None:
            raise ValueError("Could not detect self-heard victim Part 1 chirp in mic_buffer")

        t_v_self = search_start + corr.earliest_peak.sample_index
        dt_v = t_v_self - int(t_v_rx)
        if not (0 <= dt_v <= 0xFFFF):
            raise ValueError(f"Measured dt_v={dt_v} out of uint16 range [0, 65535]")
        return dt_v, t_v_self

    def build_part2_fsk(
        self,
        dt_v_samples: int,
        nonce: bytes = b"",
        sample_rate_hz: int = SAMPLE_RATE_HZ,
    ) -> tuple[VictimPacket, np.ndarray]:
        """Build the signed 64-bit packet for `dt_v` and modulate it with BFSK."""
        pkt = self.build_response_packet(sample_gap=int(dt_v_samples), nonce=nonce)
        fsk_wave = modulate_bfsk(pkt.to_bytes(), sample_rate_hz=sample_rate_hz)
        return pkt, fsk_wave

    def build_causal_reply(
        self,
        dt_v_samples: int,
        nonce: bytes = b"",
        sample_rate_hz: int = SAMPLE_RATE_HZ,
        guard_gap_samples: int = FSK_GUARD_GAP_SAMPLES,
    ) -> VictimReplyWaveform:
        """Assemble the full causal two-part reply: [Part 1 chirp | 80 ms guard gap | Part 2 BFSK]."""
        part1 = self.generate_part1_chirp(sample_rate_hz=sample_rate_hz)
        guard = np.zeros(max(0, int(guard_gap_samples)), dtype=np.float32)
        pkt, part2 = self.build_part2_fsk(dt_v_samples=dt_v_samples, nonce=nonce, sample_rate_hz=sample_rate_hz)
        full = np.concatenate([part1, guard, part2]).astype(np.float32)
        return VictimReplyWaveform(
            part1_chirp=part1,
            guard_gap=guard,
            part2_fsk=part2,
            packet=pkt,
            dt_v_samples=int(dt_v_samples),
            full_signal=full,
        )

    async def start(self) -> None:
        if self.is_running:
            self._active = True
            return
        self._active = True
        self._set_state(ResponderState.LISTENING)
        self._task = asyncio.create_task(self._duty_cycle_loop(), name="victim-responder")

    async def stop(self) -> None:
        self._active = False
        task = self._task
        self._task = None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._set_state(ResponderState.IDLE)

    async def set_active(self, active: bool) -> bool:
        if active:
            await self.start()
        else:
            await self.stop()
        return self._active

    async def _duty_cycle_loop(self) -> None:
        try:
            while self._active:
                self._set_state(ResponderState.LISTENING)
                await asyncio.sleep(self._listen_s)

                self._set_state(ResponderState.SLEEPING)
                if self._sleep_s > 0:
                    await asyncio.sleep(self._sleep_s)

                self._cycles_completed += 1
        except asyncio.CancelledError:
            self._set_state(ResponderState.IDLE)
            raise
        finally:
            if not self._active:
                self._set_state(ResponderState.IDLE)
