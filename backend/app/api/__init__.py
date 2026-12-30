"""FastAPI application factories for the main telemetry API (8000) and SOS API (5000)."""

from app.api.main_app import create_main_app
from app.api.sos_app import create_sos_app

__all__ = ["create_main_app", "create_sos_app"]
