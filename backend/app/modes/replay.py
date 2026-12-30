"""Deterministic REPLAY_LOG telemetry generator."""

from __future__ import annotations

from app.dsp.ranging import TrendTracker
from app.models import OperatingMode, TelemetryPacket

_DEFAULT_REPLAY_ENTRIES: tuple[dict, ...] = (
    {"victim_id": "LOG-VICTIM-A", "hmac_sha3_verified": True, "distance_m": 6.20, "bearing_deg": 120.0, "snr_db": 15.2, "corr_peaks": [0.68, 0.92, 0.37]},
    {"victim_id": "LOG-VICTIM-A", "hmac_sha3_verified": True, "distance_m": 5.85, "bearing_deg": 122.5, "snr_db": 16.0, "corr_peaks": [0.71, 0.94, 0.36]},
    {"victim_id": "LOG-VICTIM-A", "hmac_sha3_verified": True, "distance_m": 5.40, "bearing_deg": 124.0, "snr_db": 17.4, "corr_peaks": [0.74, 0.96, 0.39]},
    {"victim_id": "LOG-VICTIM-A", "hmac_sha3_verified": True, "distance_m": 5.40, "bearing_deg": 124.0, "snr_db": 17.1, "corr_peaks": [0.73, 0.95, 0.38]},
    {"victim_id": "LOG-VICTIM-A", "hmac_sha3_verified": False, "distance_m": None, "bearing_deg": None, "snr_db": 4.2, "corr_peaks": [0.31]},
    {"victim_id": "LOG-VICTIM-A", "hmac_sha3_verified": True, "distance_m": 4.95, "bearing_deg": 126.0, "snr_db": 18.8, "corr_peaks": [0.78, 0.98, 0.42]},
)


class ReplayLogGenerator:
    """Replays a deterministic sequence of recorded telemetry samples."""

    def __init__(self, entries: tuple[dict, ...] = _DEFAULT_REPLAY_ENTRIES) -> None:
        if not entries:
            raise ValueError("entries must not be empty")
        self._entries = entries
        self._index: int = 0
        self._trend = TrendTracker(window_size=3, deadband_m=0.05)

    def reset(self) -> None:
        self._index = 0
        self._trend.reset()

    def next_packet(self) -> TelemetryPacket:
        raw = self._entries[self._index % len(self._entries)]
        self._index += 1
        distance_m = raw.get("distance_m")
        trend = self._trend.update(distance_m)
        return TelemetryPacket(
            mode=OperatingMode.REPLAY_LOG,
            victim_id=raw.get("victim_id"),
            hmac_sha3_verified=bool(raw.get("hmac_sha3_verified", False)),
            distance_m=distance_m,
            trend=trend,
            bearing_deg=raw.get("bearing_deg"),
            snr_db=raw.get("snr_db"),
            corr_peaks=list(raw.get("corr_peaks", [])),
        )
