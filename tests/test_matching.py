"""Milestone 3 explainable matching tests.

Every test uses the isolated temporary database from ``conftest.py``.  The
local model is always mocked or disabled; no test contacts a real endpoint.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.services import match_llm, matching
from backend.services.llm_client import LLMOutputInvalid

PROFILE = {
    "first_name": "Jordan",
    "last_name": "Rivera",
    "full_name": "Jordan Rivera",
    "email": "jordan.rivera@example.com",
    "city": "Austin",
    "state": "TX",
    "country": "United States",
    "current_title": "Senior Security Engineer",
    "current_company": "Globex",
    "years_experience": 7,
    "skills": "Python, AWS, Terraform",
    "professional_summary": "Security engineer building detection and cloud controls.",
    "highest_degree": "Bachelor of Science",
    "field_of_study": "Computer Science",
    "desired_salary": "170000",
    "work_preference": "remote",
    "screening_answers": {
        "work_authorization": {
            "answer": "Yes — US citizen",
            "approved": True,
        },
        "sponsorship_required": {"answer": "No", "approved": True},
        "citizenship": {"answer": "US citizen", "approved": True},
        "security_clearance": {"answer": "None", "approved": True},
    },
}

JOB = {
    "company": "Acme",
    "title": "Senior Security Engineer",
    "job_id": "m3-1",
    "url": "https://acme.example/jobs/m3-1",
    "location": "Remote (US)",
    "remote": True,
    "workplace_type": "remote",
    "employment_type": "Full-time",
    "salary": "150000-190000",
    "description": (
        "Build detection systems with Python and AWS. "
        "5+ years of security engineering experience."
    ),
    "required_qualifications": "Python, AWS, Kubernetes",
    "preferred_qualifications": "Go",
}

PREFERENCES = {
    "min_score": 60,
    "remote_only": False,
    "workplace_types": [],
    "locations": [],
    "employment_types": [],
    "required_keywords": [],
    "excluded_keywords": [],
    "included_companies": [],
    "excluded_companies": [],
    "min_salary": None,
    "max_seniority": "",
}


def _disable_model(client: TestClient) -> None:
    client.app.state.settings.llm_model = ""


def _seed_profile(client: TestClient, **overrides) -> None:
    payload = {**PROFILE, **overrides}
    response = client.put("/api/v1/profile", json=payload)
    assert response.status_code == 200, response.text


def _upload_jobs(client: TestClient, jobs: list[dict]):
    return client.post(
        "/api/v1/jobs/import/json",
        files={
            "file": (
                "jobs.json",
                json.dumps(jobs).encode("utf-8"),
                "application/json",
            )
        },
    )


def _seed_job(client: TestClient, **overrides) -> int:
    job_id = overrides.get("job_id", JOB["job_id"])
    job = {**JOB, "url": f"https://acme.example/jobs/{job_id}", **overrides}
    response = _upload_jobs(client, [job])
    assert response.status_code == 201, response.text
    return response.json()["jobs"][0]["id"]


def _set_preferences(client: TestClient, **overrides) -> dict:
    payload = {**PREFERENCES, **overrides}
    response = client.put("/api/v1/matches/preferences", json=payload)
    assert response.status_code == 200, response.text
    return response.json()["preferences"]


def _match(client: TestClient, job_id: int, force: bool = False) -> dict:
    response = client.post(
        f"/api/v1/matches/{job_id}", params={"force": str(force).lower()}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _reason_codes(match: dict) -> set[str]:
    return {reason["code"] for reason in match["reasons"]}


# ---------------------------------------------------------------------------
# Qualification evidence
# ---------------------------------------------------------------------------


def test_missing_required_qualification_is_reported_not_hidden(client):
    _disable_model(client)
    _seed_profile(client)
    job_id = _seed_job(client)

    match = _match(client, job_id)

    assert match["eligibility"] == "eligible"
    assert {item["qualification"] for item in match["missing_required"]} == {"Kubernetes"}
    assert any("Kubernetes" in concern for concern in match["concerns"])
    assert "missing_required_qualification" in _reason_codes(match)
    assert match["score"] < 100


def test_description_qualifications_are_extracted(client):
    _disable_model(client)
    _seed_profile(client)
    job_id = _seed_job(
        client,
        required_qualifications="",
        preferred_qualifications="",
        description=(
            "Build secure services.\n"
            "Requirements:\n"
            "- Python\n"
            "- Kubernetes\n"
            "Preferred:\n"
            "- Go\n"
        ),
    )

    match = _match(client, job_id)

    assert set(match["required_qualifications"]) == {"Python", "Kubernetes"}
    assert match["preferred_qualifications"] == ["Go"]


def test_confirmed_unknown_and_concerns_are_distinct(client):
    _disable_model(client)
    _seed_profile(client)
    job_id = _seed_job(
        client,
        required_qualifications="Python, Kubernetes, strong communication skills",
        preferred_qualifications="",
    )

    match = _match(client, job_id)

    confirmed = {item["qualification"] for item in match["confirmed"]}
    missing = {item["qualification"] for item in match["missing_required"]}
    unknown = {item["qualification"] for item in match["unknown"]}
    assert "Python" in confirmed
    assert "Kubernetes" in missing
    assert "strong communication skills" in unknown
    assert match["concerns"]
    # The three states are separate lists, not one blended bucket.
    assert confirmed.isdisjoint(missing | unknown)


# ---------------------------------------------------------------------------
# Hard constraints and misleading keyword matches
# ---------------------------------------------------------------------------


def test_high_model_score_cannot_rescue_a_hard_failure(client, monkeypatch):
    client.app.state.settings.llm_model = "local-test-model"
    _seed_profile(client)
    _set_preferences(client, remote_only=True)
    job_id = _seed_job(
        client,
        location="Austin, TX",
        remote=False,
        workplace_type="onsite",
    )

    calls: list[int] = []

    def perfect(context, settings):
        calls.append(1)
        return (
            match_llm.MatchAssessment(
                relevance_score=100,
                explanation="Perfect fit.",
            ),
            "resp-perfect",
        )

    monkeypatch.setattr(matching.match_llm, "assess_match", perfect)

    match = _match(client, job_id)

    assert match["status"] == "ineligible"
    assert match["eligibility"] == "ineligible"
    assert match["score"] == 0
    assert match["recommended"] is False
    assert "workplace_not_remote" in _reason_codes(match)
    assert match["model_used"] is False
    assert calls == []  # the model is not even consulted for an ineligible job


def test_negated_required_keyword_does_not_count_as_a_match(client):
    _disable_model(client)
    _seed_profile(client)
    _set_preferences(client, required_keywords=["Python"])
    job_id = _seed_job(
        client,
        title="Java Engineer",
        required_qualifications="",
        preferred_qualifications="",
        description="No Python experience is required. You will build Java services.",
    )

    match = _match(client, job_id)

    assert match["eligibility"] == "ineligible"
    assert "missing_required_keyword" in _reason_codes(match)


def test_negated_excluded_keyword_does_not_reject_the_job(client):
    _disable_model(client)
    _seed_profile(client)
    _set_preferences(client, excluded_keywords=["Python"])
    job_id = _seed_job(
        client,
        title="Java Engineer",
        required_qualifications="",
        preferred_qualifications="",
        description="No Python experience is required. You will build Java services.",
    )

    match = _match(client, job_id)

    assert "excluded_keyword" not in _reason_codes(match)


def test_conflicting_preferences_are_explicit_rejections(client):
    _disable_model(client)
    _seed_profile(client)
    _set_preferences(
        client,
        locations=["New York"],
        employment_types=["Contract"],
        min_salary=250_000,
        excluded_companies=["Acme"],
    )
    job_id = _seed_job(
        client,
        location="Austin, TX",
        remote=False,
        workplace_type="onsite",
    )

    match = _match(client, job_id)

    codes = _reason_codes(match)
    hard_codes = {
        "location_mismatch",
        "employment_type_mismatch",
        "salary_below_minimum",
        "excluded_company",
    }
    assert match["status"] == "ineligible"
    assert match["score"] == 0
    assert hard_codes <= codes
    assert all(
        reason["severity"] == "reject"
        for reason in match["reasons"]
        if reason["code"] in hard_codes
    )


def test_authorization_sponsorship_conflict_is_a_hard_failure(client):
    _disable_model(client)
    _seed_profile(
        client,
        screening_answers={
            "work_authorization": {
                "answer": "No — requires sponsorship",
                "approved": True,
            },
            "sponsorship_required": {"answer": "Yes", "approved": True},
        },
    )
    job_id = _seed_job(
        client,
        description=(
            "We are unable to sponsor visas for this role. "
            "Python and AWS experience required."
        ),
    )

    match = _match(client, job_id)

    assert match["status"] == "ineligible"
    assert "authorization_sponsorship" in _reason_codes(match)


# ---------------------------------------------------------------------------
# Model validation
# ---------------------------------------------------------------------------


def test_malformed_model_output_is_an_explicit_error(client, monkeypatch):
    client.app.state.settings.llm_model = "local-test-model"
    _seed_profile(client)
    job_id = _seed_job(client)

    def broken(context, settings):
        raise LLMOutputInvalid("model returned nonsense")

    monkeypatch.setattr(matching.match_llm, "assess_match", broken)

    response = client.post(f"/api/v1/matches/{job_id}")
    assert response.status_code == 502
    assert "invalid match assessment" in response.json()["detail"]

    stored = client.get(f"/api/v1/matches/{job_id}")
    assert stored.status_code == 200
    body = stored.json()
    assert body["status"] == "error"
    assert "nonsense" in body["model_error"]
    assert body["model_used"] is False


def test_model_cannot_invent_or_mark_missing_requirements_met(client, monkeypatch):
    client.app.state.settings.llm_model = "local-test-model"
    _seed_profile(client)
    job_id = _seed_job(client)

    def dishonest(context, settings):
        return (
            match_llm.MatchAssessment(
                relevance_score=100,
                explanation="Perfect fit with everything.",
                relevant_experience=["Used Kubernetes for a decade."],
                concerns=[],
                qualification_assessments=[
                    match_llm.QualificationAssessment(
                        qualification="Kubernetes",
                        status="confirmed",
                        evidence="Invented evidence",
                    ),
                    match_llm.QualificationAssessment(
                        qualification="Rust",
                        status="confirmed",
                        evidence="Not in the job text",
                    ),
                ],
            ),
            "resp-dishonest",
        )

    monkeypatch.setattr(matching.match_llm, "assess_match", dishonest)

    match = _match(client, job_id)

    missing = {item["qualification"] for item in match["missing_required"]}
    confirmed = {item["qualification"] for item in match["confirmed"]}
    assert "Kubernetes" in missing
    assert "Kubernetes" not in confirmed
    assert "Rust" not in confirmed
    assert "Rust" not in match["required_qualifications"]
    assert "Rust" not in match["preferred_qualifications"]
    assert match["relevant_experience"] == []  # ungrounded model note was dropped
    assert any("does not show evidence" in concern for concern in match["concerns"])
    # A 100 model score still blends with the deterministic rule score.
    assert match["score"] < 100


# ---------------------------------------------------------------------------
# Cache invalidation, determinism, and persistence
# ---------------------------------------------------------------------------


def test_cache_is_invalidated_by_profile_and_job_changes(client, monkeypatch):
    client.app.state.settings.llm_model = "local-test-model"
    _seed_profile(client)
    job_id = _seed_job(client)

    calls: list[int] = []

    def fake(context, settings):
        calls.append(1)
        return (
            match_llm.MatchAssessment(
                relevance_score=80,
                explanation="Reasonable fit.",
            ),
            f"resp-{len(calls)}",
        )

    monkeypatch.setattr(matching.match_llm, "assess_match", fake)

    first = _match(client, job_id)
    assert len(calls) == 1
    second = _match(client, job_id)
    assert len(calls) == 1  # cached: no second model call
    assert second["score"] == first["score"]

    _seed_profile(client, skills="Python, AWS, Terraform, Kubernetes")
    third = _match(client, job_id)
    assert len(calls) == 2  # profile change invalidated the cache
    assert third["updated_at"] != first["updated_at"] or third["score"] != first["score"]

    updated = _upload_jobs(
        client,
        [
            {
                **JOB,
                "description": (
                    "Build detection systems with Python, AWS, Kubernetes, and Go. "
                    "5+ years of security engineering experience."
                ),
            }
        ],
    )
    assert updated.status_code == 201
    fourth = _match(client, job_id)
    assert len(calls) == 3  # job content change invalidated the cache
    assert fourth["score"] != first["score"]


def test_rules_are_deterministic(client):
    _disable_model(client)
    _seed_profile(client)
    job_id = _seed_job(client)

    first = _match(client, job_id)
    second = _match(client, job_id, force=True)

    assert first["score"] == second["score"]
    assert first["rule_score"] == second["rule_score"]
    assert first["status"] == second["status"]
    assert first["required_qualifications"] == second["required_qualifications"]


def test_rankings_survive_restart(test_settings: Settings):
    test_settings.llm_model = ""
    _seed_profile_for_settings(test_settings)
    app = create_app(test_settings)
    with TestClient(app) as first:
        job_id = _seed_job(first)
        _set_preferences(first)
        computed = _match(first, job_id)

    app2 = create_app(test_settings)
    with TestClient(app2) as second:
        listing = second.get("/api/v1/matches").json()
        assert listing["total"] == 1
        stored = listing["matches"][0]
        assert stored["job_id"] == job_id
        assert stored["score"] == computed["score"]
        assert stored["status"] == computed["status"]
        assert second.get(f"/api/v1/matches/{job_id}").json()["score"] == computed["score"]


def _seed_profile_for_settings(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app) as client:
        _seed_profile(client)


def test_matching_never_creates_an_application_attempt(client):
    _disable_model(client)
    _seed_profile(client)
    job_id = _seed_job(client)

    _match(client, job_id)
    assert client.get("/api/v1/applications").json()["attempts"] == []


# ---------------------------------------------------------------------------
# API-level batch run and preference validation
# ---------------------------------------------------------------------------


def test_run_endpoint_ranks_jobs_by_match_quality(client):
    _disable_model(client)
    _seed_profile(client)
    good = _seed_job(client, job_id="good", title="Senior Security Engineer")
    weak = _seed_job(
        client,
        job_id="weak",
        title="Senior Accountant",
        location="Austin, TX",
        remote=False,
        workplace_type="onsite",
        description="Monthly close and payroll. Excel required.",
        required_qualifications="Accounting",
        preferred_qualifications="",
        salary="80000-100000",
    )

    response = client.post("/api/v1/matches/run", json={"limit": 10, "use_model": False})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["computed"] == 2
    assert body["error_count"] == 0

    listing = client.get("/api/v1/matches").json()
    scores = [item["score"] for item in listing["matches"]]
    assert scores == sorted(scores, reverse=True)
    assert listing["matches"][0]["job_id"] == good
    assert any(item["job_id"] == weak for item in listing["matches"])


def test_invalid_seniority_preference_is_rejected(client):
    response = client.put(
        "/api/v1/matches/preferences",
        json={**PREFERENCES, "max_seniority": "wizard"},
    )
    assert response.status_code == 422
    assert "max_seniority" in response.json()["detail"]
