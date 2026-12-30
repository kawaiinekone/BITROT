"""Shared application state for both port 8000 and port 5000 FastAPI servers."""

from __future__ import annotations

from app.models import OperatingMode, TelemetryPacket
from app.modes.live_audio import LiveAudioWrapper
from app.modes.replay import ReplayLogGenerator
from app.modes.sim_fpga import SimFpgaGenerator
from app.victim.responder import VictimResponder


class AppState:
    """Single in-process state container shared by the main API and SOS API."""

    def __init__(self, initial_mode: OperatingMode = OperatingMode.SIM_FPGA) -> None:
        self.mode: OperatingMode = initial_mode
        self.responder = VictimResponder()
        self.sim_fpga = SimFpgaGenerator()
        self.replay_log = ReplayLogGenerator()
        self.live_audio = LiveAudioWrapper()
        self._last_telemetry: TelemetryPacket = self.sim_fpga.next_packet()

    @property
    def last_telemetry(self) -> TelemetryPacket:
        return self._last_telemetry

    def set_mode(self, new_mode: OperatingMode) -> OperatingMode:
        previous = self.mode
        if previous == OperatingMode.LIVE_AUDIO and new_mode != OperatingMode.LIVE_AUDIO:
            self.live_audio.stop_active_ranging()
        self.mode = new_mode
        if new_mode == OperatingMode.SIM_FPGA:
            self.sim_fpga.reset()
        elif new_mode == OperatingMode.REPLAY_LOG:
            self.replay_log.reset()
        elif new_mode == OperatingMode.LIVE_AUDIO:
            self.live_audio.start_active_ranging()
        return previous

    def next_telemetry(self) -> TelemetryPacket:
        if self.mode == OperatingMode.SIM_FPGA:
            pkt = self.sim_fpga.next_packet()
        elif self.mode == OperatingMode.REPLAY_LOG:
            pkt = self.replay_log.next_packet()
        else:
            pkt = self._sample_live_audio()
        self._last_telemetry = pkt
        return pkt

    def _sample_live_audio(self) -> TelemetryPacket:
        return self.live_audio.get_latest_telemetry()

    async def shutdown(self) -> None:
        self.live_audio.stop_active_ranging()
        await self.responder.stop()
