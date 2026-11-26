"""FastAPI application entry point.

Run from the repository root:

    uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.v1.router import api_router
from .config.settings import Settings, get_settings
from .database.session import build_engine, build_session_factory, init_db


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the FastAPI application.

    The app factory accepts explicit settings so tests can use an isolated
    temporary SQLite database.
    """
    app_settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = build_engine(app_settings)
        session_factory = build_session_factory(engine)
        init_db(engine, session_factory)
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.settings = app_settings
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title=app_settings.app_name,
        version=app_settings.app_version,
        description=(
            "Local-first job search and application management. "
            "Candidate data stays on this machine."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=[app_settings.frontend_origin],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(api_router, prefix="/api/v1")

    @app.get("/", tags=["system"])
    def root() -> dict[str, str]:
        return {
            "service": app_settings.app_name,
            "version": app_settings.app_version,
            "health": "/api/v1/health",
            "meta": "/api/v1/meta",
            "docs": "/docs",
        }

    return app


app = create_app()
