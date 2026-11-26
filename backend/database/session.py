"""Engine, session factory, and schema initialization."""

from __future__ import annotations

from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..config.settings import Settings
from .base import Base
from .models import SchemaVersion

CURRENT_SCHEMA_VERSION = 1


def build_engine(settings: Settings) -> Engine:
    """Create a SQLAlchemy engine for the configured database."""
    settings.ensure_directories()
    url = settings.resolved_database_url
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, pool_pre_ping=True)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory bound to ``engine``."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def init_db(engine: Engine, session_factory: sessionmaker[Session]) -> None:
    """Create tables and seed the schema version row.

    Milestone 0 uses ``create_all``. Before Milestone 1 ships, replace this
    with a real migration path (for example Alembic) if the schema changes.
    """
    Base.metadata.create_all(bind=engine)
    with session_factory() as session:
        existing = session.scalar(select(SchemaVersion).limit(1))
        if existing is None:
            session.add(SchemaVersion(id=1, version=CURRENT_SCHEMA_VERSION))
            session.commit()
