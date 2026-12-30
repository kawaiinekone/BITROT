"""Entrypoint launching both FastAPI Uvicorn servers (ports 8000 and 5000) in one process."""

from __future__ import annotations

import asyncio

import uvicorn

from app.api.main_app import create_main_app
from app.api.sos_app import create_sos_app
from app.config import (
    MAIN_API_HOST,
    MAIN_API_PORT,
    SOS_API_HOST,
    SOS_API_PORT,
)
from app.state import AppState


def create_apps(state: AppState | None = None):
    shared_state = state if state is not None else AppState()
    return shared_state, create_main_app(shared_state), create_sos_app(shared_state)


async def run_servers(
    main_host: str = MAIN_API_HOST,
    main_port: int = MAIN_API_PORT,
    sos_host: str = SOS_API_HOST,
    sos_port: int = SOS_API_PORT,
) -> None:
    state, main_app, sos_app = create_apps()

    main_config = uvicorn.Config(
        main_app,
        host=main_host,
        port=main_port,
        log_level="info",
    )
    sos_config = uvicorn.Config(
        sos_app,
        host=sos_host,
        port=sos_port,
        log_level="info",
    )

    main_server = uvicorn.Server(main_config)
    sos_server = uvicorn.Server(sos_config)

    try:
        await asyncio.gather(main_server.serve(), sos_server.serve())
    finally:
        await state.shutdown()


def main() -> None:
    asyncio.run(run_servers())


if __name__ == "__main__":
    main()
