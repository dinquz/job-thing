"""Settings tests."""

from __future__ import annotations

from pathlib import Path

from backend.config.settings import Settings


def test_defaults_are_local_only(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        database_url=None,
    )
    assert settings.host == "127.0.0.1"
    assert settings.resolved_database_url.endswith("job_app.db")
    assert settings.llm_base_url.startswith("http://127.0.0.1:")


def test_environment_overrides(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LJA_LLM_MODEL", "local-test-model")
    monkeypatch.setenv("LJA_LLM_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("LJA_DATA_DIR", str(tmp_path / "custom-data"))

    settings = Settings(_env_file=None)
    assert settings.llm_model == "local-test-model"
    assert settings.llm_base_url == "http://127.0.0.1:9999/v1"
    assert settings.resolved_data_dir == (tmp_path / "custom-data").resolve()
