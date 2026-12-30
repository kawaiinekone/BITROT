"""Integration tests for FastAPI apps (port 8000 main API, port 5000 SOS API, WS /ws)."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.main import create_apps
from app.models import OperatingMode, TelemetryPacket

REQUIRED_WS_KEYS = {
    "mode",
    "victim_id",
    "hmac_sha3_verified",
    "distance_m",
    "trend",
    "bearing_deg",
    "snr_db",
    "corr_peaks",
}


def test_health_status_mode_and_shared_sos_state() -> None:
    state, main_app, sos_app = create_apps()
    main_client = TestClient(main_app)
    sos_client = TestClient(sos_app)

    r_health = main_client.get("/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    assert r_health.json()["sos_active"] is False

    r_mode = main_client.post("/mode", json={"mode": "REPLAY_LOG"})
    assert r_mode.status_code == 200
    assert r_mode.json()["mode"] == "REPLAY_LOG"
    assert r_mode.json()["previous_mode"] == "SIM_FPGA"

    r_status = main_client.get("/status")
    assert r_status.status_code == 200
    assert r_status.json()["mode"] == "REPLAY_LOG"

    # Activate SOS via port-5000 app and verify shared state on port-8000 app
    r_sos_on = sos_client.post("/sos", json={"active": True})
    assert r_sos_on.status_code == 200
    assert r_sos_on.json()["active"] is True
    assert state.responder.active is True

    r_health_on = main_client.get("/health")
    assert r_health_on.json()["sos_active"] is True

    # Deactivate SOS gracefully
    r_sos_off = sos_client.post("/sos", json={"active": False})
    assert r_sos_off.status_code == 200
    assert r_sos_off.json()["active"] is False
    assert r_sos_off.json()["responder_running"] is False
    assert state.responder.state.value == "IDLE"


def test_ws_telemetry_schema_and_no_nan() -> None:
    _, main_app, _ = create_apps()
    client = TestClient(main_app)

    with client.websocket_connect("/ws") as ws:
        raw_text = ws.receive_text()
        payload = json.loads(raw_text)
        assert set(payload.keys()) == REQUIRED_WS_KEYS
        validated = TelemetryPacket.model_validate(payload)
        assert validated.mode == OperatingMode.SIM_FPGA
        assert validated.hmac_sha3_verified is True
        # Ensure strict JSON without NaN/Infinity tokens
        json.dumps(payload, allow_nan=False)


def test_telemetry_model_sanitizes_nan_and_inf() -> None:
    pkt = TelemetryPacket(
        mode=OperatingMode.SIM_FPGA,
        distance_m=float("nan"),
        bearing_deg=float("inf"),
        snr_db=float("-inf"),
        corr_peaks=[0.8, float("nan"), float("inf"), 0.4],
    )
    assert pkt.distance_m is None
    assert pkt.bearing_deg is None
    assert pkt.snr_db is None
    assert pkt.corr_peaks == [0.8, 0.4]
