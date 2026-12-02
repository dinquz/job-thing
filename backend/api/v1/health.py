"""System health and metadata endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...config.settings import Settings
from ..deps import get_db

router = APIRouter(tags=["system"])

NEXT_MILESTONE = "M2 — Job discovery and normalization"


@router.get("/health")
def health(request: Request, db: Session = Depends(get_db)) -> JSONResponse:
    """Return service, database, and configuration health.

    This endpoint never calls the LLM. It reports whether a model is
    configured, not whether the model server is currently reachable.
    """
    settings: Settings = request.app.state.settings
    database_error: str | None = None
    try:
        db.execute(text("SELECT 1"))
        database_ok = True
    except Exception as exc:  # noqa: BLE001 - health must report, not crash
        database_ok = False
        database_error = str(exc)

    database_url = settings.resolved_database_url
    sqlite_path = settings.sqlite_path
    payload: dict[str, Any] = {
        "status": "ok" if database_ok else "degraded",
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "database": {
            "ok": database_ok,
            "engine": "sqlite" if database_url.startswith("sqlite") else "other",
            "path": str(sqlite_path) if sqlite_path else None,
            "error": database_error,
        },
        "llm": {
            "configured": settings.llm_configured,
            "base_url": settings.llm_base_url,
            "model": settings.llm_model or None,
        },
        "data_dir": str(settings.resolved_data_dir),
        "next_milestone": NEXT_MILESTONE,
    }
    return JSONResponse(status_code=200 if database_ok else 503, content=payload)


@router.get("/meta")
def meta(request: Request) -> dict[str, Any]:
    """Return lightweight project metadata for the dashboard shell."""
    settings: Settings = request.app.state.settings
    return {
        "service": settings.app_name,
        "version": settings.app_version,
        "environment": settings.environment,
        "milestone": "M1 — Resume ingestion and verified profile complete",
        "next_milestone": NEXT_MILESTONE,
        "api": "/api/v1",
        "docs": "/docs",
    }
