"""Milestone 2 job discovery tests: import, dedupe, persistence, and logs.

Every test uses the isolated temporary database from ``conftest.py``; nothing
here touches ``data/job_app.db`` or the network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.providers.importing import (
    fingerprint_for,
    normalize_url,
    validate_public_job_url,
)
from backend.providers.local_json import LocalJsonProvider, row_to_posting


# ---------------------------------------------------------------------------
# URL normalization and fingerprinting
# ---------------------------------------------------------------------------


def test_normalize_url_drops_tracking_and_fragment():
    a = normalize_url("HTTPS://Example.com/jobs/123/?utm_source=x&b=2&a=1#apply")
    b = normalize_url("https://example.com/jobs/123?a=1&b=2")
    assert a == b
    assert a == "https://example.com/jobs/123?a=1&b=2"


def test_normalize_url_rejects_non_http():
    assert normalize_url("javascript:alert(1)") == ""
    assert normalize_url("ftp://example.com/job") == ""
    assert normalize_url("") == ""


def test_validate_public_job_url_rejects_local_targets():
    for url in (
        "http://localhost/job",
        "http://127.0.0.1/job",
        "http://10.0.0.5/job",
        "http://192.168.1.10/job",
        "file:///etc/passwd",
        "https://user:pass@example.com/job",
    ):
        with pytest.raises(ValueError):
            validate_public_job_url(url)
    assert validate_public_job_url("https://example.com/jobs/1")


def test_fingerprint_prefers_stable_id_over_url():
    by_id_a = fingerprint_for("local_json", "acme", "job-1", normalize_url("https://a.example/1"))
    by_id_b = fingerprint_for("local_json", "acme", "job-1", normalize_url("https://a.example/2"))
    by_url = fingerprint_for("local_json", "acme", "", normalize_url("https://a.example/1"))
    assert by_id_a == by_id_b
    assert by_id_a != by_url


# ---------------------------------------------------------------------------
# Local JSON parsing
# ---------------------------------------------------------------------------


def test_local_json_dedupes_by_stable_id():
    provider = LocalJsonProvider()
    batch = provider.load(
        [
            {
                "source": "local_json",
                "company": "Acme",
                "title": "Engineer",
                "job_id": "abc-1",
                "url": "https://acme.example/jobs/1?utm_source=a",
            },
            {
                "source": "local_json",
                "company": "Acme",
                "title": "Engineer (republished)",
                "job_id": "abc-1",
                "url": "https://acme.example/jobs/1?utm_source=b",
            },
        ]
    )
    assert len(batch.postings) == 1
    assert batch.issues == []


def test_local_json_dedupes_by_normalized_url_without_id():
    provider = LocalJsonProvider()
    batch = provider.load(
        [
            {
                "company": "Acme",
                "title": "Engineer",
                "url": "https://acme.example/jobs/1?utm_campaign=x",
            },
            {
                "company": "Acme",
                "title": "Engineer",
                "url": "https://acme.example/jobs/1?ref=feed",
            },
        ]
    )
    assert len(batch.postings) == 1


def test_local_json_reports_missing_fields_without_guessing():
    posting, issues = row_to_posting({"company": "Acme"})
    assert posting is None
    assert issues[0].error_type == "missing_fields"
    assert "title" in issues[0].message


def test_local_json_rejects_invalid_url():
    posting, issues = row_to_posting(
        {"company": "Acme", "title": "Engineer", "url": "http://localhost/job"}
    )
    assert posting is None
    assert issues[0].error_type == "invalid_url"


def test_local_json_requires_identity():
    posting, issues = row_to_posting({"company": "Acme", "title": "Engineer"})
    assert posting is None
    assert issues[0].error_type == "missing_identity"


def test_local_json_keeps_valid_rows_when_one_is_inconsistent():
    provider = LocalJsonProvider()
    batch = provider.load(
        [
            {"company": "Acme", "title": "Good", "job_id": "1"},
            {"company": "Acme", "title": "Bad", "url": "not-a-url"},
            "not-an-object",
        ]
    )
    assert len(batch.postings) == 1
    assert {issue.error_type for issue in batch.issues} == {"invalid_url", "invalid_row"}
    assert batch.status == "partial"


def test_local_json_invalid_date_is_reported_not_invented():
    provider = LocalJsonProvider()
    batch = provider.load(
        [
            {
                "company": "Acme",
                "title": "Engineer",
                "job_id": "1",
                "posted_at": "not a date",
            }
        ]
    )
    assert len(batch.postings) == 1
    assert batch.postings[0].posted_at is None
    assert batch.issues[0].error_type == "invalid_date"


# ---------------------------------------------------------------------------
# API: local JSON import
# ---------------------------------------------------------------------------


def _upload_json(client: TestClient, payload, name: str = "jobs.json"):
    body = payload if isinstance(payload, str) else json.dumps(payload)
    return client.post(
        "/api/v1/jobs/import/json",
        files={"file": (name, body.encode("utf-8"), "application/json")},
    )


def test_import_json_endpoint_stores_and_dedupes(client):
    payload = [
        {
            "company": "Acme",
            "title": "Backend Engineer",
            "job_id": "acme-1",
            "url": "https://acme.example/jobs/1?utm_source=a",
            "location": "Remote (US)",
            "remote": True,
            "employment_type": "Full-time",
            "posted_at": "2026-11-30T12:00:00Z",
            "description": "<p>Build APIs.</p>",
            "required_qualifications": "Python",
        },
        {
            "company": "Acme",
            "title": "Backend Engineer",
            "job_id": "acme-1",
            "url": "https://acme.example/jobs/1?utm_source=b",
        },
    ]
    response = _upload_json(client, payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["run"]["stored_new"] == 1
    assert len(body["jobs"]) == 1
    job = body["jobs"][0]
    assert job["company"] == "Acme"
    assert job["required_qualifications"] == "Python"
    assert job["description"] == "Build APIs."

    listing = client.get("/api/v1/jobs")
    assert listing.status_code == 200
    assert listing.json()["total"] == 1


def test_import_json_malformed_returns_readable_error(client):
    response = _upload_json(client, "{not json")
    assert response.status_code == 422
    assert "Could not parse JSON" in response.json()["detail"]

    runs = client.get("/api/v1/jobs/discovery/runs").json()["runs"]
    assert runs[0]["status"] == "error"
    assert runs[0]["errors"][0]["error_type"] == "invalid_json"


def test_import_json_wrong_shape_returns_readable_error(client):
    response = _upload_json(client, {"nope": []})
    assert response.status_code == 422
    assert "list of jobs" in response.json()["detail"]


def test_import_json_skips_bad_rows_but_stores_good_ones(client):
    response = _upload_json(
        client,
        [
            {"company": "Acme", "title": "Engineer", "job_id": "1"},
            {"company": "Acme"},
        ],
    )
    assert response.status_code == 201
    body = response.json()
    assert body["run"]["stored_new"] == 1
    assert body["run"]["error_count"] == 1
    assert body["run"]["status"] == "partial"


# ---------------------------------------------------------------------------
# API: manual URL import (fake HTTP client)
# ---------------------------------------------------------------------------


JOBPAGE = """
<html><head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "JobPosting",
  "title": "Staff Platform Engineer",
  "hiringOrganization": {"@type": "Organization", "name": "Globex"},
  "jobLocation": {"@type": "Place", "address": {
      "@type": "PostalAddress", "addressLocality": "Austin", "addressRegion": "TX"
  }},
  "datePosted": "2026-11-28",
  "employmentType": "FULL_TIME",
  "url": "https://globex.example/jobs/42",
  "identifier": {"@type": "PropertyValue", "value": "globex-42"},
  "description": "<p>Run the platform.</p>",
  "qualifications": "Kubernetes"
}
</script>
</head><body></body></html>
"""


class FakeHttp:
    def __init__(self, text: str = "", robots: str = "", error: Exception | None = None):
        self.text = text
        self.robots = robots
        self.error = error
        self.requests: list[str] = []

    def robots_allowed(self, url: str) -> bool:
        return True

    def get_text(self, url: str) -> str:
        self.requests.append(url)
        if self.error is not None:
            raise self.error
        return self.text


def test_import_url_parses_jsonld_and_stores(client, monkeypatch):
    from backend.api.v1 import jobs as jobs_api

    fake = FakeHttp(text=JOBPAGE)
    monkeypatch.setattr(jobs_api, "_manual_client", lambda settings: fake)

    response = client.post(
        "/api/v1/jobs/import/url", json={"url": "https://globex.example/jobs/42"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["jobs"][0]["title"] == "Staff Platform Engineer"
    assert body["jobs"][0]["company"] == "Globex"
    assert body["jobs"][0]["required_qualifications"] == "Kubernetes"
    assert body["run"]["stored_new"] == 1
    assert fake.requests == ["https://globex.example/jobs/42"]


def test_import_url_without_jsonld_reports_error(client, monkeypatch):
    from backend.api.v1 import jobs as jobs_api

    monkeypatch.setattr(jobs_api, "_manual_client", lambda settings: FakeHttp(text="<html></html>"))
    response = client.post(
        "/api/v1/jobs/import/url", json={"url": "https://globex.example/jobs/42"}
    )
    assert response.status_code == 422
    assert "JobPosting" in response.json()["detail"]
    runs = client.get("/api/v1/jobs/discovery/runs").json()["runs"]
    assert runs[0]["errors"][0]["error_type"] == "no_jobposting"


def test_import_url_http_failure_is_recorded(client, monkeypatch):
    from backend.api.v1 import jobs as jobs_api

    monkeypatch.setattr(
        jobs_api,
        "_manual_client",
        lambda settings: FakeHttp(error=RuntimeError("boom")),
    )
    response = client.post(
        "/api/v1/jobs/import/url", json={"url": "https://globex.example/jobs/42"}
    )
    assert response.status_code == 502
    assert "Could not fetch" in response.json()["detail"]
    runs = client.get("/api/v1/jobs/discovery/runs").json()["runs"]
    assert runs[0]["status"] == "error"
    assert runs[0]["error_count"] == 1


def test_import_url_rejects_private_target_without_fetching(client, monkeypatch):
    from backend.api.v1 import jobs as jobs_api

    fake = FakeHttp(text=JOBPAGE)
    monkeypatch.setattr(jobs_api, "_manual_client", lambda settings: fake)
    response = client.post("/api/v1/jobs/import/url", json={"url": "http://127.0.0.1/job"})
    assert response.status_code == 422
    assert fake.requests == []


def test_import_url_duplicate_is_updated_not_duplicated(client, monkeypatch):
    from backend.api.v1 import jobs as jobs_api

    monkeypatch.setattr(jobs_api, "_manual_client", lambda settings: FakeHttp(text=JOBPAGE))
    first = client.post(
        "/api/v1/jobs/import/url", json={"url": "https://globex.example/jobs/42"}
    )
    second = client.post(
        "/api/v1/jobs/import/url", json={"url": "https://globex.example/jobs/42?utm_source=x"}
    )
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.json()["run"]["stored_new"] == 0
    listing = client.get("/api/v1/jobs").json()
    assert listing["total"] == 1


# ---------------------------------------------------------------------------
# API: list, search, filters, detail
# ---------------------------------------------------------------------------


def _seed_jobs(client: TestClient):
    payload = [
        {
            "company": "Acme",
            "title": "Backend Engineer",
            "job_id": "a1",
            "location": "Remote (US)",
            "remote": True,
            "employment_type": "Full-time",
            "posted_at": "2026-11-30T12:00:00Z",
            "source": "feed",
        },
        {
            "company": "Globex",
            "title": "Data Analyst",
            "job_id": "g1",
            "location": "Austin, TX",
            "remote": False,
            "employment_type": "Contract",
            "posted_at": "2026-11-20T12:00:00Z",
            "source": "local_json",
        },
        {
            "company": "Initech",
            "title": "Platform Engineer",
            "job_id": "i1",
            "location": "Remote (EU)",
            "remote": True,
            "employment_type": "Full-time",
            "posted_at": "2026-12-01T12:00:00Z",
            "source": "feed",
        },
    ]
    assert _upload_json(client, payload).status_code == 201


def test_list_jobs_search_and_filters(client):
    _seed_jobs(client)

    by_q = client.get("/api/v1/jobs", params={"q": "engineer"}).json()
    assert {job["company"] for job in by_q["jobs"]} == {"Acme", "Initech"}

    by_company = client.get("/api/v1/jobs", params={"company": "globex"}).json()
    assert [job["title"] for job in by_company["jobs"]] == ["Data Analyst"]

    by_location = client.get("/api/v1/jobs", params={"location": "Austin"}).json()
    assert [job["company"] for job in by_location["jobs"]] == ["Globex"]

    by_type = client.get("/api/v1/jobs", params={"employment_type": "Contract"}).json()
    assert [job["company"] for job in by_type["jobs"]] == ["Globex"]

    by_remote = client.get("/api/v1/jobs", params={"remote": "true"}).json()
    assert {job["company"] for job in by_remote["jobs"]} == {"Acme", "Initech"}

    by_source = client.get("/api/v1/jobs", params={"source": "local_json"}).json()
    assert [job["company"] for job in by_source["jobs"]] == ["Globex"]


def test_list_jobs_sorting_and_pagination(client):
    _seed_jobs(client)

    newest = client.get("/api/v1/jobs", params={"sort": "newest"}).json()
    assert newest["jobs"][0]["company"] == "Initech"

    oldest = client.get("/api/v1/jobs", params={"sort": "oldest"}).json()
    assert oldest["jobs"][0]["company"] == "Globex"

    page = client.get("/api/v1/jobs", params={"limit": 1, "offset": 1}).json()
    assert page["total"] == 3
    assert len(page["jobs"]) == 1


def test_job_detail_and_404(client):
    _seed_jobs(client)
    job_id = client.get("/api/v1/jobs").json()["jobs"][0]["id"]

    detail = client.get(f"/api/v1/jobs/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["job"]["id"] == job_id

    missing = client.get("/api/v1/jobs/999999")
    assert missing.status_code == 404


# ---------------------------------------------------------------------------
# Persistence across restart
# ---------------------------------------------------------------------------


def test_v2_database_gets_m2_columns_and_tables_additively(test_settings):
    """An existing v2 ``jobs`` table must be upgraded in place, not rewritten."""
    import sqlite3

    from backend.database.session import build_engine, build_session_factory, init_db

    db_path = test_settings.resolved_data_dir / "job_app.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY,
                fingerprint VARCHAR(40) NOT NULL,
                company VARCHAR(255) NOT NULL,
                company_slug VARCHAR(255) NOT NULL,
                ats VARCHAR(50) NOT NULL,
                ats_job_id VARCHAR(255) NOT NULL,
                title VARCHAR(500) NOT NULL,
                location VARCHAR(1000) NOT NULL,
                remote BOOLEAN NOT NULL,
                department VARCHAR(500) NOT NULL,
                employment_type VARCHAR(255) NOT NULL,
                posted_at DATETIME,
                updated_at DATETIME,
                url TEXT NOT NULL,
                apply_url TEXT NOT NULL,
                description_text TEXT NOT NULL,
                salary VARCHAR(1000) NOT NULL,
                source VARCHAR(255) NOT NULL,
                raw_json TEXT NOT NULL,
                is_open BOOLEAN NOT NULL,
                first_seen_at DATETIME NOT NULL,
                last_seen_at DATETIME NOT NULL,
                closed_at DATETIME,
                fetched_at DATETIME NOT NULL
            )
            """
        )

    engine = build_engine(test_settings)
    init_db(engine, build_session_factory(engine))

    with sqlite3.connect(db_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(jobs)")}
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert {
        "url_key",
        "required_qualifications",
        "preferred_qualifications",
        "date_kind",
        "workplace_type",
    } <= columns
    assert {"job_discovery_runs", "job_discovery_errors"} <= tables
    # The original columns are untouched.
    assert {"raw_json", "fingerprint", "is_open"} <= columns


def test_jobs_survive_restart(test_settings):
    payload = [
        {"company": "Acme", "title": "Engineer", "job_id": "persist-1"},
    ]
    app = create_app(test_settings)
    with TestClient(app) as first:
        assert _upload_json(first, payload).status_code == 201

    app2 = create_app(test_settings)
    with TestClient(app2) as second:
        listing = second.get("/api/v1/jobs").json()
        assert listing["total"] == 1
        assert listing["jobs"][0]["title"] == "Engineer"
        runs = second.get("/api/v1/jobs/discovery/runs").json()["runs"]
        assert runs and runs[0]["kind"] == "local_json"


# ---------------------------------------------------------------------------
# Discovery logs and per-source isolation
# ---------------------------------------------------------------------------


def test_scrape_run_records_source_errors_and_stores_postings(client, monkeypatch):
    from backend.api.v1 import jobs as jobs_api
    from backend.providers.job_sources import JobPosting

    class FakeResult:
        csv_path = Path("C:/fake/exports/jobs_x.csv")
        total_fetched = 1
        matched = 1
        skipped_no_date = 0
        too_young = 0
        too_old = 0
        duplicates = 0
        already_seen = 0
        not_remote = 0
        not_us = 0
        seniority_excluded = 0
        below_match = 0
        per_source = {"good": 1, "bad": 0}
        errors = ["bad: HTTP 503 from feed"]
        postings = [
            JobPosting(
                source="good",
                title="Engineer",
                company="Acme",
                url="https://acme.example/1",
                job_id="1",
            )
        ]

        @property
        def ran_at(self):
            from datetime import datetime, timezone

            return datetime(2026, 12, 1, tzinfo=timezone.utc)

    monkeypatch.setattr(jobs_api, "run_scrape", lambda **kwargs: FakeResult())
    response = client.post("/api/v1/jobs/scrape", json={})
    assert response.status_code == 200
    body = response.json()
    assert body["stored_new"] == 1

    runs = client.get("/api/v1/jobs/discovery/runs").json()["runs"]
    scrape_run = next(run for run in runs if run["kind"] == "feed_scrape")
    assert scrape_run["status"] == "partial"
    assert scrape_run["error_count"] == 1
    assert scrape_run["errors"][0]["source"] == "bad"
    assert "HTTP 503" in scrape_run["errors"][0]["message"]
    assert client.get("/api/v1/jobs").json()["total"] == 1


def test_store_does_not_erase_known_values_with_empty_ones(client):
    first = [
        {
            "company": "Acme",
            "title": "Engineer",
            "job_id": "keep-1",
            "location": "Austin",
            "description": "Real description",
        }
    ]
    second = [{"company": "Acme", "title": "Engineer", "job_id": "keep-1"}]
    assert _upload_json(client, first).status_code == 201
    assert _upload_json(client, second).status_code == 201
    job = client.get("/api/v1/jobs").json()["jobs"][0]
    assert job["location"] == "Austin"
    assert job["description"] == "Real description"
