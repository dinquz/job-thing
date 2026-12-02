"""Smoke tests for the Milestone 0 HTTP surface."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_root_reports_service_links(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "Local Job Agent"
    assert body["health"] == "/api/v1/health"


def test_health_reports_database_ok(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"]["ok"] is True
    assert body["database"]["engine"] == "sqlite"
    assert body["database"]["error"] is None
    assert body["llm"]["configured"] is True
    assert body["llm"]["model"] == "test-model"


def test_meta_reports_current_and_next_milestone(client: TestClient) -> None:
    response = client.get("/api/v1/meta")
    assert response.status_code == 200
    body = response.json()
    assert body["milestone"].startswith("M1")
    assert body["next_milestone"].startswith("M2")
