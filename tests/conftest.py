"""Shared pytest fixtures.

Every test gets its own temporary SQLite database. Tests must never touch the
real ``data/job_app.db``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    data_dir = tmp_path / "data"
    database_url = f"sqlite:///{(data_dir / 'job_app.db').as_posix()}"
    return Settings(
        _env_file=None,
        environment="test",
        data_dir=data_dir,
        database_url=database_url,
        llm_model="test-model",
    )


@pytest.fixture()
def client(test_settings: Settings) -> Iterator[TestClient]:
    app = create_app(test_settings)
    with TestClient(app) as test_client:
        yield test_client
