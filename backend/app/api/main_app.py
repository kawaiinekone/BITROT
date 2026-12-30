"""Main FastAPI application (port 8000): health, status, mode switch, and /ws telemetry."""

from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.config import WS_BROADCAST_INTERVAL_S
from app.models import (
    HealthResponse,
    ModeRequest,
    ModeResponse,
    StatusResponse,
    TelemetryPacket,
)
from app.state import AppState

CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
]


def create_main_app(state: AppState) -> FastAPI:
    """Create the port-8000 FastAPI app bound to the given shared `AppState`."""
    app = FastAPI(title="EchoBeacon Main API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.shared = state

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            mode=state.mode,
            sos_active=state.responder.active,
            responder_state=state.responder.state.value,
        )

    @app.get("/status", response_model=StatusResponse)
    async def status() -> StatusResponse:
        return StatusResponse(
            mode=state.mode,
            sos_active=state.responder.active,
            responder_state=state.responder.state.value,
            audio_available=state.live_audio.available,
            audio_device=state.live_audio.device_name,
            telemetry=state.last_telemetry,
        )

    @app.post("/mode", response_model=ModeResponse)
    async def set_mode(req: ModeRequest) -> ModeResponse:
        previous = state.set_mode(req.mode)
        return ModeResponse(mode=state.mode, previous_mode=previous)

    @app.websocket("/ws")
    async def telemetry_ws(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            while True:
                packet: TelemetryPacket = state.next_telemetry()
                payload_json = json.dumps(packet.model_dump(mode="json"), allow_nan=False)
                await websocket.send_text(payload_json)
                await asyncio.sleep(WS_BROADCAST_INTERVAL_S)
        except WebSocketDisconnect:
            return
        except asyncio.CancelledError:
            return

    return app
