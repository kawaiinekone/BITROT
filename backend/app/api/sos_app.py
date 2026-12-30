"""SOS FastAPI application (port 5000): POST /sos sharing the exact same responder state."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.models import SosRequest, SosResponse
from app.state import AppState

CORS_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
]


def create_sos_app(state: AppState) -> FastAPI:
    """Create the port-5000 SOS FastAPI app bound to the given shared `AppState`."""
    app = FastAPI(title="EchoBeacon SOS API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.shared = state

    @app.post("/sos", response_model=SosResponse)
    async def set_sos(req: SosRequest) -> SosResponse:
        await state.responder.set_active(req.active)
        return SosResponse(
            active=state.responder.active,
            responder_running=state.responder.is_running,
            responder_state=state.responder.state.value,
        )

    return app
