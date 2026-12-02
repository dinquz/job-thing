"""Milestone 1: resume ingestion, duplicate handling, facts, and model safety.

Every test uses a synthetic resume and the isolated temp database from
``conftest.py``.  No test touches ``data/job_app.db`` or a real model.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.config.settings import Settings
from backend.database.models import SchemaVersion
from backend.database.session import CURRENT_SCHEMA_VERSION, init_db
from backend.schemas.resume import ResumeExtraction
from backend.services import llm_client
from backend.services.resume_ingest import deterministic_extraction, extract_text

SYNTHETIC_RESUME = """\
Jordan Rivera
jordan.rivera@example.com | (555) 201-8899 | Chicago, IL
https://www.linkedin.com/in/jordanrivera | https://github.com/jrivera-sec

Summary
Security engineer with 6 years of experience in detection engineering and
incident response. Built and maintained SIEM detections for a 4,000-host fleet.

Skills
Python, Go, Splunk SPL, Sigma, Threat Hunting, AWS Security

Experience
Senior Security Engineer at Northwind Systems
2019 - Present
Detections and response for cloud workloads.

Education
Bachelor of Science in Computer Science
DePaul University, 2018
"""


@pytest.fixture()
def no_model(client: TestClient) -> TestClient:
    """Keep tests deterministic: no local model is assumed to be running."""
    client.app.state.settings.llm_model = ""
    return client


def _upload(client: TestClient, name: str, content: bytes, mime: str):
    return client.post(
        "/api/v1/profile/resume",
        files={"file": (name, content, mime)},
    )


def test_text_resume_is_parsed_into_suggestions(no_model: TestClient) -> None:
    response = _upload(
        no_model, "jordan_resume.txt", SYNTHETIC_RESUME.encode("utf-8"), "text/plain"
    )
    assert response.status_code == 201, response.text
    body = response.json()

    assert body["resume"]["filename"] == "jordan_resume.txt"
    assert body["resume"]["exists"] is True
    ingestion = body["ingestion"]
    assert ingestion["status"] == "parsed"
    assert ingestion["llm_used"] is False

    values = {item["field"]: item["value"] for item in ingestion["fields"]}
    assert values["email"] == "jordan.rivera@example.com"
    assert values["phone"] == "(555) 201-8899"
    assert values["first_name"] == "Jordan"
    assert values["last_name"] == "Rivera"
    assert values["city"] == "Chicago"
    assert values["state"] == "IL"
    assert values["current_title"] == "Senior Security Engineer"
    assert values["current_company"] == "Northwind Systems"
    assert values["years_experience"] == "6.0"
    assert values["highest_degree"] == "Bachelor of Science in Computer Science"
    assert values["university"] == "DePaul University, 2018"
    skills = [
        item["value"] for item in ingestion["fields"] if item["field"] == "skill"
    ]
    assert "Python" in skills
    assert "Splunk SPL" in skills


def test_extraction_does_not_silently_fill_the_profile(no_model: TestClient) -> None:
    before = no_model.get("/api/v1/profile").json()["profile"]
    assert before["full_name"] is None

    _upload(no_model, "resume.txt", SYNTHETIC_RESUME.encode("utf-8"), "text/plain")

    after = no_model.get("/api/v1/profile").json()["profile"]
    assert after["full_name"] is None
    assert after["email"] is None
    assert after["resume_id"] is not None


def test_extracted_facts_start_unverified(no_model: TestClient) -> None:
    _upload(no_model, "resume.txt", SYNTHETIC_RESUME.encode("utf-8"), "text/plain")

    facts = no_model.get("/api/v1/profile/facts").json()["facts"]
    assert facts, "expected extracted facts"
    assert all(fact["verified"] is False for fact in facts)
    assert {fact["source"] for fact in facts} == {"resume_text"}
    email_fact = next(f for f in facts if f["fact_type"] == "email")
    assert email_fact["fact_value"] == "jordan.rivera@example.com"


def test_duplicate_upload_is_rejected_without_storing_twice(
    no_model: TestClient, test_settings: Settings
) -> None:
    content = SYNTHETIC_RESUME.encode("utf-8")
    first = _upload(no_model, "resume.txt", content, "text/plain")
    assert first.status_code == 201

    second = _upload(no_model, "resume-copy.txt", content, "text/plain")
    assert second.status_code == 409
    assert "already uploaded" in second.json()["detail"]

    uploads = list((test_settings.resolved_data_dir / "uploads").iterdir())
    assert len(uploads) == 1


def test_reupload_creates_a_version_and_reports_conflicts(
    no_model: TestClient, test_settings: Settings
) -> None:
    first = _upload(no_model, "resume.txt", SYNTHETIC_RESUME.encode("utf-8"), "text/plain")
    assert first.status_code == 201

    saved = no_model.put(
        "/api/v1/profile",
        json={"full_name": "Jordan A. Rivera", "email": "jordan.rivera@example.com"},
    )
    assert saved.status_code == 200

    # A changed file (different bytes) becomes a new version, not an overwrite.
    changed = SYNTHETIC_RESUME.replace(
        "Jordan Rivera\n", "Jordan Rivera\n\n"
    )
    second = _upload(no_model, "resume-v2.txt", changed.encode("utf-8"), "text/plain")
    assert second.status_code == 201
    ingestion = second.json()["ingestion"]
    assert ingestion["status"] == "parsed"
    assert any(c["field"] == "full_name" for c in ingestion["conflicts"])

    # Both versions are kept on disk.
    uploads = sorted((test_settings.resolved_data_dir / "uploads").iterdir())
    assert len(uploads) == 2

    # The profile keeps the user's value; the difference was only reported.
    profile = no_model.get("/api/v1/profile").json()["profile"]
    assert profile["full_name"] == "Jordan A. Rivera"
    assert profile["email"] == "jordan.rivera@example.com"


def test_malformed_pdf_is_stored_and_reported(no_model: TestClient) -> None:
    response = _upload(
        no_model, "broken.pdf", b"%PDF-1.4 not really a pdf", "application/pdf"
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["ingestion"]["status"] == "parse_failed"
    assert body["ingestion"]["warnings"]
    assert body["resume"]["exists"] is True
    # No candidate is invented for an unreadable file.
    assert body["ingestion"]["candidate_id"] is None


def test_unsupported_extension_is_rejected(no_model: TestClient) -> None:
    response = _upload(no_model, "resume.exe", b"MZ", "application/octet-stream")
    assert response.status_code == 422


def test_docx_resume_is_parsed(no_model: TestClient, tmp_path: Path) -> None:
    docx = pytest.importorskip("docx")
    document = docx.Document()
    for line in [
        "Priya Nair",
        "priya.nair@example.com | (555) 411-2233 | Austin, TX",
        "Skills: Kubernetes, Terraform, Python",
        "Summary",
        "Platform engineer with 8 years of experience building internal platforms.",
    ]:
        document.add_paragraph(line)
    path = tmp_path / "priya.docx"
    document.save(path)

    response = _upload(
        no_model,
        "priya.docx",
        path.read_bytes(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert response.status_code == 201, response.text
    values = {
        item["field"]: item["value"]
        for item in response.json()["ingestion"]["fields"]
    }
    assert values["email"] == "priya.nair@example.com"
    assert values["city"] == "Austin"
    assert values["years_experience"] == "8.0"


def test_invalid_model_output_falls_back_to_deterministic_parse(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.app.state.settings.llm_model = "local-test-model"

    def explode(text: str, settings: Settings):
        raise llm_client.LLMOutputInvalid("model returned nonsense")

    monkeypatch.setattr(llm_client, "extract_resume", explode)

    response = _upload(client, "resume.txt", SYNTHETIC_RESUME.encode(), "text/plain")
    assert response.status_code == 201
    ingestion = response.json()["ingestion"]
    assert ingestion["llm_used"] is False
    assert any("Local model extraction skipped" in warning for warning in ingestion["warnings"])
    values = {item["field"]: item["value"] for item in ingestion["fields"]}
    assert values["email"] == "jordan.rivera@example.com"


def test_valid_model_output_fills_gaps_and_is_marked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.app.state.settings.llm_model = "local-test-model"

    def fake_extract(text: str, settings: Settings):
        return (
            ResumeExtraction(
                current_title="Staff Security Engineer",
                skills=["Rust", "eBPF"],
                years_experience=9,
            ),
            "response-1",
        )

    monkeypatch.setattr(llm_client, "extract_resume", fake_extract)

    # A resume with no title line, so the model's value is the only source.
    text = "Jordan Rivera\njordan.rivera@example.com\nSkills: Python"
    response = _upload(client, "resume.txt", text.encode(), "text/plain")
    assert response.status_code == 201
    ingestion = response.json()["ingestion"]
    assert ingestion["llm_used"] is True

    by_field = {item["field"]: item for item in ingestion["fields"]}
    assert by_field["current_title"]["source"] == "local_llm"
    assert by_field["current_title"]["value"] == "Staff Security Engineer"
    # Deterministic values are not replaced by the model.
    assert by_field["email"]["source"] == "resume_text"
    assert by_field["email"]["value"] == "jordan.rivera@example.com"


def test_model_endpoint_must_be_local() -> None:
    with pytest.raises(llm_client.LLMEndpointNotLocal):
        llm_client.ensure_local_endpoint("https://api.openai.com/v1")
    with pytest.raises(llm_client.LLMEndpointNotLocal):
        llm_client.ensure_local_endpoint("http://192.168.1.20:1234/v1")
    # Loopback variants are accepted.
    llm_client.ensure_local_endpoint("http://127.0.0.1:1234/v1")
    llm_client.ensure_local_endpoint("http://localhost:1234/v1")


def test_unconfigured_model_is_not_called(no_model: TestClient) -> None:
    response = _upload(no_model, "resume.txt", SYNTHETIC_RESUME.encode(), "text/plain")
    # _disable_model clears the model name, so no call is attempted and no
    # "skipped" warning is emitted.
    assert response.json()["ingestion"]["warnings"] == []


def test_extraction_drops_invalid_values() -> None:
    extraction = ResumeExtraction.model_validate(
        {
            "email": "not-an-email",
            "years_experience": 900,
            "graduation_year": 1200,
            "linkedin_url": "linkedin.com/in/someone",
            "skills": "Python, python, , Go",
        }
    )
    assert extraction.email is None
    assert extraction.years_experience is None
    assert extraction.graduation_year is None
    assert extraction.linkedin_url == "https://linkedin.com/in/someone"
    assert extraction.skills == ["Python", "Go"]


def test_deterministic_extraction_invents_nothing() -> None:
    extraction = deterministic_extraction("Some notes with no contact details.")
    assert extraction.email is None
    assert extraction.phone is None
    assert extraction.first_name is None
    assert extraction.skills == []


def test_facts_can_be_added_edited_verified_and_deleted(client: TestClient) -> None:
    created = client.post(
        "/api/v1/profile/facts",
        json={"fact_type": "certification", "fact_value": "OSCP"},
    )
    assert created.status_code == 201
    fact = created.json()["fact"]
    assert fact["verified"] is True
    assert fact["source"] == "manual"

    updated = client.put(
        f"/api/v1/profile/facts/{fact['id']}",
        json={"fact_value": "OSCP (2024)", "verified": True},
    )
    assert updated.status_code == 200
    assert updated.json()["fact"]["fact_value"] == "OSCP (2024)"

    missing = client.put("/api/v1/profile/facts/999999", json={"verified": True})
    assert missing.status_code == 404

    deleted = client.delete(f"/api/v1/profile/facts/{fact['id']}")
    assert deleted.status_code == 204

    remaining = client.get("/api/v1/profile/facts").json()["facts"]
    assert all(row["id"] != fact["id"] for row in remaining)


def test_unapproved_screening_answers_are_not_usable(client: TestClient) -> None:
    response = client.put(
        "/api/v1/profile",
        json={
            "screening_answers": {
                "work_authorization": {"answer": "Yes", "approved": False}
            }
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["screening_answers"]["work_authorization"]["answer"] == "Yes"
    assert body["screening_answers"]["work_authorization"]["approved"] is False


def test_ingestion_and_profile_survive_restart(test_settings: Settings) -> None:
    from backend.main import create_app

    first_app = create_app(test_settings)
    with TestClient(first_app) as first:
        first.app.state.settings.llm_model = ""
        response = first.post(
            "/api/v1/profile/resume",
            files={"file": ("resume.txt", SYNTHETIC_RESUME.encode(), "text/plain")},
        )
        assert response.status_code == 201
        first.put(
            "/api/v1/profile",
            json={"full_name": "Jordan Rivera", "email": "jordan.rivera@example.com"},
        )

    second_app = create_app(test_settings)
    with TestClient(second_app) as second:
        profile = second.get("/api/v1/profile").json()["profile"]
        assert profile["full_name"] == "Jordan Rivera"
        facts = second.get("/api/v1/profile/facts").json()["facts"]
        assert any(f["fact_type"] == "email" for f in facts)


def test_additive_migration_upgrades_an_old_database(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    db_path = data_dir / "job_app.db"

    # Simulate a schema-1 database: no content_hash / verified / source columns.
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE resumes (id INTEGER PRIMARY KEY, filename VARCHAR(255) "
            "NOT NULL, file_path VARCHAR(1000) NOT NULL, mime_type VARCHAR(100), "
            "file_size INTEGER NOT NULL, uploaded_at DATETIME NOT NULL, "
            "candidate_id INTEGER)"
        )
        connection.execute(
            "CREATE TABLE verified_facts (id INTEGER PRIMARY KEY, fact_type VARCHAR(50) "
            "NOT NULL, fact_value TEXT NOT NULL, confidence_score NUMERIC NOT NULL, "
            "created_at DATETIME NOT NULL)"
        )
        connection.commit()

    settings = Settings(
        _env_file=None,
        environment="test",
        data_dir=data_dir,
        database_url=f"sqlite:///{db_path.as_posix()}",
    )
    from backend.database.session import build_engine, build_session_factory

    engine = build_engine(settings)
    init_db(engine, build_session_factory(engine))

    with sqlite3.connect(db_path) as connection:
        resume_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(resumes)")
        }
        fact_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(verified_facts)")
        }
    assert "content_hash" in resume_columns
    assert {"verified", "source"} <= fact_columns

    with build_session_factory(engine)() as session:
        version = session.scalar(select(SchemaVersion))
        assert version is not None
        assert version.version == CURRENT_SCHEMA_VERSION
