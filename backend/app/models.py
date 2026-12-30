"""Pydantic models for API payloads and WebSocket telemetry."""

from __future__ import annotations

import math
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator


def _sanitize_finite(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    if not isinstance(value, (int, float)):
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return float(value)


class OperatingMode(str, Enum):
    SIM_FPGA = "SIM_FPGA"
    REPLAY_LOG = "REPLAY_LOG"
    LIVE_AUDIO = "LIVE_AUDIO"


class Trend(str, Enum):
    CLOSER = "CLOSER"
    FARTHER = "FARTHER"
    STABLE = "STABLE"
    UNKNOWN = "UNKNOWN"


class TelemetryPacket(BaseModel):
    """Exact WebSocket telemetry schema emitted every 250 ms."""

    mode: OperatingMode
    victim_id: Optional[str] = None
    hmac_sha3_verified: bool = False
    distance_m: Optional[float] = None
    trend: Trend = Trend.UNKNOWN
    bearing_deg: Optional[float] = None
    snr_db: Optional[float] = None
    corr_peaks: list[float] = Field(default_factory=list)

    @field_validator("distance_m", "bearing_deg", "snr_db", mode="before")
    @classmethod
    def reject_non_finite(cls, v: Optional[float]) -> Optional[float]:
        return _sanitize_finite(v)

    @field_validator("corr_peaks", mode="before")
    @classmethod
    def sanitize_peaks(cls, v: Optional[list[float]]) -> list[float]:
        if not v:
            return []
        cleaned: list[float] = []
        for item in v:
            safe = _sanitize_finite(item)
            if safe is not None:
                cleaned.append(round(safe, 6))
        return cleaned


class ModeRequest(BaseModel):
    mode: OperatingMode


class ModeResponse(BaseModel):
    mode: OperatingMode
    previous_mode: OperatingMode


class SosRequest(BaseModel):
    active: bool


class SosResponse(BaseModel):
    active: bool
    responder_running: bool
    responder_state: str


class HealthResponse(BaseModel):
    status: str = "ok"
    mode: OperatingMode
    sos_active: bool
    responder_state: str


class StatusResponse(BaseModel):
    mode: OperatingMode
    sos_active: bool
    responder_state: str
    audio_available: bool
    audio_device: Optional[str] = None
    telemetry: TelemetryPacket
