"""Tests that SQLite is initialized and state survives a reconnect."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.config.settings import Settings
from backend.database.models import AppState, SchemaVersion
from backend.database.session import CURRENT_SCHEMA_VERSION


def test_database_file_and_tables_exist(client: TestClient, test_settings: Settings) -> None:
    # Start the app (TestClient fixture does this) and read the configured path.
    assert test_settings.sqlite_path is not None
    db_path: Path = test_settings.sqlite_path
    assert db_path.exists()

    with sqlite3.connect(db_path) as connection:
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert {"schema_version", "app_state"} <= tables


def test_schema_version_is_seeded(client: TestClient) -> None:
    session_factory = client.app.state.session_factory
    with session_factory() as session:
        row = session.scalar(select(SchemaVersion).limit(1))
        assert row is not None
        assert row.version == CURRENT_SCHEMA_VERSION


def test_app_state_persists_across_sessions(client: TestClient) -> None:
    session_factory = client.app.state.session_factory
    with session_factory() as session:
        session.add(AppState(key="smoke", value="persisted"))
        session.commit()

    with session_factory() as session:
        row = session.get(AppState, "smoke")
        assert row is not None
        assert row.value == "persisted"
