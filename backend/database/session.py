"""Engine, session factory, and schema initialization."""

from __future__ import annotations

from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..config.settings import Settings
from .base import Base
from .models import SchemaVersion

CURRENT_SCHEMA_VERSION = 3

# Additive columns introduced after the first release. ``create_all`` only
# creates missing tables, so existing databases need an explicit ALTER. Each
# entry is (table, column, DDL type/default). Keep this idempotent and
# additive: never drop or rewrite user data (DECISIONS.md D-007).
_ADDITIVE_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("resumes", "content_hash", "VARCHAR(64)"),
    ("verified_facts", "verified", "BOOLEAN NOT NULL DEFAULT 0"),
    ("verified_facts", "source", "VARCHAR(30) NOT NULL DEFAULT 'resume_text'"),
    ("jobs", "url_key", "VARCHAR(2048) NOT NULL DEFAULT ''"),
    ("jobs", "required_qualifications", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "preferred_qualifications", "TEXT NOT NULL DEFAULT ''"),
    ("jobs", "date_kind", "VARCHAR(20) NOT NULL DEFAULT 'posted'"),
    ("jobs", "workplace_type", "VARCHAR(50) NOT NULL DEFAULT ''"),
)


def _apply_additive_migrations(engine: Engine) -> None:
    """Add columns that ``create_all`` cannot add to existing tables."""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, column, ddl in _ADDITIVE_COLUMNS:
            if table not in existing_tables:
                continue
            columns = {col["name"] for col in inspector.get_columns(table)}
            if column in columns:
                continue
            connection.execute(
                text(f'ALTER TABLE {table} ADD COLUMN {column} {ddl}')
            )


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
    _apply_additive_migrations(engine)
    with session_factory() as session:
        existing = session.scalar(select(SchemaVersion).limit(1))
        if existing is None:
            session.add(SchemaVersion(id=1, version=CURRENT_SCHEMA_VERSION))
            session.commit()
        elif existing.version < CURRENT_SCHEMA_VERSION:
            existing.version = CURRENT_SCHEMA_VERSION
            session.commit()
