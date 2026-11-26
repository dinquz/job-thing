"""Profile, field mapping, and one-click application tests.

The browser integration test is skipped automatically when Playwright or its
Chromium build is unavailable.  Everything else runs without a browser.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.config.settings import Settings
from backend.database.models import (
    ApplicantProfile,
    ApplicationAttempt,
    Candidate,
    Resume,
    ScreeningAnswer,
)
from backend.main import create_app
from backend.services.application_service import (
    DuplicateApplicationError,
    ProfileIncompleteError,
    start_application,
)
from backend.services.form_mapping import (
    FieldDescriptor,
    build_fill_plan,
    classify_field,
)
from backend.services.profile_service import (
    get_approved_answers,
    get_or_create_profile,
    save_resume,
)


@pytest.fixture()
def session(client: TestClient):
    factory = client.app.state.session_factory
    with factory() as db:
        yield db


def _resume_for(settings: Settings, name: str = "resume.pdf") -> Resume:
    settings.ensure_directories()
    path = settings.resolved_data_dir / "uploads" / name
    path.write_bytes(b"%PDF-1.4 synthetic resume")
    return Resume(
        filename=name,
        file_path=str(path),
        mime_type="application/pdf",
        file_size=path.stat().st_size,
    )


def _complete_profile(client: TestClient, settings: Settings) -> dict:
    response = client.put(
        "/api/v1/profile",
        json={
            "first_name": "Ada",
            "last_name": "Lovelace",
            "full_name": "Ada Lovelace",
            "email": "ada@example.com",
            "phone": "555-0100",
            "city": "Chicago",
            "state": "IL",
            "country": "United States",
            "linkedin_url": "https://www.linkedin.com/in/ada",
            "current_title": "Security Engineer",
            "current_company": "Analytical Engines",
            "years_experience": 7,
            "highest_degree": "Bachelor of Science",
            "university": "Example University",
            "skills": "Python, threat intelligence, reverse engineering",
            "professional_summary": "Security engineer focused on detection.",
            "desired_salary": "150000",
            "work_preference": "Remote",
            "available_start_date": "2 weeks",
            "willing_to_relocate": False,
            "screening_answers": {
                "work_authorization": {
                    "question": "Are you legally authorized to work in the United States?",
                    "answer": "Yes",
                    "approved": True,
                },
                "criminal_history": {
                    "question": "Have you ever been convicted of a felony?",
                    "answer": "No",
                    "approved": True,
                },
            },
        },
    )
    client.post(
        "/api/v1/profile/resume",
        files={"file": ("resume.pdf", b"%PDF-1.4 synthetic", "application/pdf")},
    )
    return response


def test_profile_is_seeded_and_editable(client: TestClient) -> None:
    response = client.get("/api/v1/profile")
    assert response.status_code == 200
    body = response.json()
    assert body["profile"]["id"] == 1
    assert "Email" in body["missing_for_apply"]
    assert "Resume file" in body["missing_for_apply"]

    saved = client.put(
        "/api/v1/profile",
        json={
            "full_name": "Grace Hopper",
            "email": "grace@example.com",
            "phone": "555-0199",
            "skills": "COBOL, compilers",
            "screening_answers": {
                "work_authorization": {
                    "question": "Authorized to work?",
                    "answer": "Yes — US citizen",
                    "approved": True,
                }
            },
        },
    )
    assert saved.status_code == 200
    profile = saved.json()["profile"]
    assert profile["full_name"] == "Grace Hopper"
    assert profile["email"] == "grace@example.com"
    assert saved.json()["screening_answers"]["work_authorization"]["approved"] is True

    reloaded = client.get("/api/v1/profile").json()
    assert reloaded["profile"]["full_name"] == "Grace Hopper"
    assert reloaded["screening_answers"]["work_authorization"]["answer"] == "Yes — US citizen"


def test_profile_persists_across_app_restart(test_settings: Settings) -> None:
    with TestClient(create_app(test_settings)) as first:
        response = first.put(
            "/api/v1/profile",
            json={"full_name": "Persisted Person", "email": "persist@example.com"},
        )
        assert response.status_code == 200

    with TestClient(create_app(test_settings)) as second:
        body = second.get("/api/v1/profile").json()
        assert body["profile"]["full_name"] == "Persisted Person"
        assert body["profile"]["email"] == "persist@example.com"


def test_profile_seeds_from_existing_candidate(client: TestClient, session, test_settings: Settings) -> None:
    resume = _resume_for(test_settings)
    session.add(resume)
    session.flush()
    session.add(
        Candidate(
            first_name="Yahor",
            last_name="Karpovich",
            full_name="Yahor Karpovich",
            email="yahor@example.com",
            phone="224-324-1094",
            linkedin_url="https://www.linkedin.com/in/yahor",
            location_city="Chicago",
            location_state="IL",
            professional_summary="Security researcher.",
            skills="python; ghidra; nmap",
            current_role="Security Engineer",
            current_company="Example",
            total_experience_years=6,
            highest_degree="Bachelor of Science",
            university="Example University",
            resume_id=resume.id,
        )
    )
    session.commit()

    body = client.get("/api/v1/profile").json()
    assert body["profile"]["full_name"] == "Yahor Karpovich"
    assert body["profile"]["email"] == "yahor@example.com"
    assert body["profile"]["seeded_from_resume"] is True
    assert body["profile"]["resume_id"] == resume.id
    assert body["resume"]["filename"] == "resume.pdf"


def test_screening_answers_require_explicit_approval(client: TestClient, session) -> None:
    client.put(
        "/api/v1/profile",
        json={
            "full_name": "Test Person",
            "screening_answers": {
                "work_authorization": {"answer": "Yes", "approved": False},
            },
        },
    )
    assert get_approved_answers(session) == {}

    client.put(
        "/api/v1/profile",
        json={
            "screening_answers": {
                "work_authorization": {"answer": "Yes", "approved": True},
            },
        },
    )
    assert get_approved_answers(session) == {"work_authorization": "Yes"}


def test_profile_rejects_invalid_email(client: TestClient) -> None:
    response = client.put("/api/v1/profile", json={"email": "not-an-email"})
    assert response.status_code == 422


def test_resume_upload_attaches_to_profile(client: TestClient, test_settings: Settings) -> None:
    response = client.post(
        "/api/v1/profile/resume",
        files={"file": ("ResumeB.pdf", b"%PDF-1.4 fake", "application/pdf")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["resume"]["filename"] == "ResumeB.pdf"
    assert body["profile"]["resume_id"] == body["resume"]["id"]
    assert body["resume"]["exists"] is True

    rejected = client.post(
        "/api/v1/profile/resume",
        files={"file": ("resume.exe", b"nope", "application/octet-stream")},
    )
    assert rejected.status_code == 422


def test_field_mapping_core_fields() -> None:
    fields = [
        FieldDescriptor(key="f1", name="first_name", label="First Name", required=True),
        FieldDescriptor(key="f2", name="last_name", label="Last Name", required=True),
        FieldDescriptor(key="f3", name="email", type="email", label="Email Address", required=True),
        FieldDescriptor(key="f4", name="phone", type="tel", label="Phone"),
        FieldDescriptor(key="f5", name="linkedin", type="url", label="LinkedIn Profile"),
        FieldDescriptor(key="f6", name="current_company", label="Current Company"),
        FieldDescriptor(
            key="f7",
            tag="select",
            name="years_experience",
            label="Years of Experience",
            options=(
                {"value": "", "label": "Select..."},
                {"value": "0-2", "label": "0-2 years"},
                {"value": "3-5", "label": "3-5 years"},
                {"value": "6-10", "label": "6-10 years"},
                {"value": "10+", "label": "10+ years"},
            ),
        ),
        FieldDescriptor(
            key="f8",
            tag="select",
            name="degree",
            label="Highest Degree",
            options=(
                {"value": "bachelor", "label": "Bachelor's Degree"},
                {"value": "master", "label": "Master's Degree"},
            ),
        ),
        FieldDescriptor(key="f9", tag="textarea", name="skills", label="Skills"),
        FieldDescriptor(key="f10", type="checkbox", name="willing_to_relocate", label="Willing to relocate"),
        FieldDescriptor(key="f11", type="file", name="resume_upload", label="Upload Resume", required=True),
        FieldDescriptor(key="f12", name="unknown_widget", label="Favorite color"),
    ]
    profile = {
        "first_name": "Ada",
        "last_name": "Lovelace",
        "full_name": "Ada Lovelace",
        "email": "ada@example.com",
        "phone": "555-0100",
        "linkedin_url": "https://www.linkedin.com/in/ada",
        "current_company": "Analytical Engines",
        "years_experience": 7,
        "highest_degree": "Bachelor of Science",
        "skills": "Python, compilers",
        "willing_to_relocate": True,
    }
    plan = build_fill_plan(fields, profile, {}, resume_path="C:/tmp/resume.pdf")

    by_key = {action.field_key: action for action in plan.actions}
    assert by_key["f1"].value == "Ada"
    assert by_key["f3"].value == "ada@example.com"
    assert by_key["f7"].option_value == "6-10"
    assert by_key["f8"].option_value == "bachelor"
    assert by_key["f10"].kind == "checkbox"
    assert by_key["f11"].kind == "file"
    assert "f12" not in by_key
    assert plan.missing_required == []


def test_sensitive_fields_need_approved_answers() -> None:
    fields = [
        FieldDescriptor(
            key="auth",
            tag="select",
            name="work_authorization",
            label="Are you legally authorized to work in the US?",
            required=True,
            options=(
                {"value": "", "label": "Select..."},
                {"value": "yes", "label": "Yes"},
                {"value": "no", "label": "No"},
            ),
        ),
        FieldDescriptor(
            key="criminal",
            type="checkbox",
            name="criminal_history",
            label="Have you ever been convicted of a felony?",
        ),
    ]

    without_approval = build_fill_plan(fields, {}, {})
    assert without_approval.actions == []
    assert {item["key"] for item in without_approval.sensitive_pending} == {
        "work_authorization",
        "criminal_history",
    }

    approved = build_fill_plan(
        fields,
        {},
        {"work_authorization": "Yes", "criminal_history": "No"},
    )
    by_key = {action.field_key: action for action in approved.actions}
    assert by_key["auth"].option_value == "yes"
    assert by_key["auth"].sensitive is True
    assert by_key["criminal"].value == "no"


def test_country_aliases_match_every_us_spelling() -> None:
    field = FieldDescriptor(
        key="country",
        tag="select",
        label="Country",
        options=(
            {"value": "", "label": "Select..."},
            {"value": "us", "label": "United States of America"},
            {"value": "ca", "label": "Canada"},
        ),
    )
    for profile_country in ("US", "USA", "United States", "United States of America"):
        plan = build_fill_plan([field], {"country": profile_country}, {})
        assert len(plan.actions) == 1, profile_country
        assert plan.actions[0].option_value == "us", profile_country


def test_spoken_screening_answers_map_to_yes_no_options() -> None:
    yes_no = ({"value": "yes", "label": "Yes"}, {"value": "no", "label": "No"})
    veteran = (
        {
            "value": "i am not a protected veteran",
            "label": "I am not a protected veteran",
        },
    )
    cases = (
        ("hispanic", "Are you Hispanic/Latino?", "race_ethnicity", "I am not Hispanic", yes_no, "no"),
        ("citizen", "Are you a US Citizen and resident?", "citizenship", "I am a US citizen", yes_no, "yes"),
        ("veteran", "Veteran Status", "veteran_status", "No", veteran, "i am not a protected veteran"),
    )
    for key, label, answer_key, answer, options, expected in cases:
        field = FieldDescriptor(key=key, tag="select", label=label, required=True, options=options)
        plan = build_fill_plan([field], {}, {answer_key: answer})
        assert len(plan.actions) == 1, key
        assert plan.actions[0].option_value == expected, key
        assert plan.actions[0].sensitive_key == answer_key


def test_custom_combobox_is_resolved_at_fill_time() -> None:
    field = FieldDescriptor(
        key="country_select",
        id="question_1",
        label="Country",
        combobox=True,
        required=True,
    )
    plan = build_fill_plan([field], {"country": "United States"}, {})
    assert plan.actions[0].kind == "combobox"
    assert plan.actions[0].value == "United States"
    assert plan.actions[0].option_value is None
    assert plan.actions[0].profile_key == "country"


def test_required_and_already_filled_fields() -> None:
    fields = [
        FieldDescriptor(key="email", name="email", type="email", label="Email", required=True),
        FieldDescriptor(key="first", name="first_name", label="First Name", value="Ada"),
        FieldDescriptor(
            key="degree",
            tag="select",
            name="degree",
            label="Highest Degree",
            required=True,
            options=({"value": "master", "label": "Master's Degree"},),
        ),
    ]
    plan = build_fill_plan(fields, {"first_name": "Ada", "highest_degree": "PhD"}, {})
    assert "Email" in plan.missing_required
    assert "Highest Degree" in plan.missing_required
    assert any(item["field"] == "First Name" for item in plan.skipped)


def test_classify_field_ignores_password_and_hidden() -> None:
    assert classify_field(FieldDescriptor(key="p", type="password", label="Password")) is None
    assert classify_field(FieldDescriptor(key="h", type="hidden", label="Email")) is None
    assert classify_field(FieldDescriptor(key="n", label="Full Name")).profile_key == "full_name"


def test_start_application_requires_complete_profile(client: TestClient) -> None:
    response = client.post(
        "/api/v1/applications",
        json={"job_url": "https://example.com/jobs/1", "job_title": "Security Engineer"},
    )
    assert response.status_code == 409
    assert "Full name" in response.json()["detail"]["missing"]


def test_start_application_creates_attempt_and_prevents_duplicates(
    client: TestClient,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _complete_profile(client, test_settings)

    launched: list[tuple[int, Settings]] = []

    def fake_launcher(attempt_id: int, settings: Settings) -> int:
        launched.append((attempt_id, settings))
        return 4242

    monkeypatch.setattr("backend.services.application_service.launch_helper", fake_launcher)

    response = client.post(
        "/api/v1/applications",
        json={
            "job_url": "https://example.com/jobs/security",
            "job_title": "Security Engineer",
            "company": "Example",
            "source": "greenhouse:example",
        },
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert "4242" in body["message"]
    assert launched and launched[0][0] == body["id"]

    duplicate = client.post(
        "/api/v1/applications",
        json={"job_url": "https://example.com/jobs/security"},
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["attempt_id"] == body["id"]

    listed = client.get("/api/v1/applications").json()["attempts"]
    assert len(listed) == 1
    assert listed[0]["job_title"] == "Security Engineer"

    closed = client.post(f"/api/v1/applications/{body['id']}/close")
    assert closed.status_code == 200
    assert closed.json()["close_requested"] is True


def test_service_raises_incomplete_profile(session, test_settings: Settings) -> None:
    with pytest.raises(ProfileIncompleteError):
        start_application(
            session,
            test_settings,
            job_url="https://example.com/jobs/1",
            launcher=lambda *_: 1,
        )


def test_apply_helper_has_no_submit_or_click_path() -> None:
    root = Path(__file__).resolve().parents[1]
    for relative in ("scripts/apply_helper.py", "backend/services/browser_autofill.py"):
        source = (root / relative).read_text(encoding="utf-8")
        # Clicks are only used to open a dropdown and choose one of its
        # options.  There is no path that clicks a Submit button or presses
        # Enter in a form.
        assert "keyboard.press" not in source
        assert "submit(" not in source
        assert 'button[type="submit"]' not in source
        assert 'get_by_role("button"' not in source
        click_lines = [line.strip() for line in source.splitlines() if ".click(" in line]
        assert all("option" in line.lower() for line in click_lines), click_lines


def test_profile_row_is_singleton(session) -> None:
    profile, seeded = get_or_create_profile(session)
    assert profile.id == 1
    assert seeded is False or seeded is True
    again, _ = get_or_create_profile(session)
    assert again.id == 1
    assert session.query(ApplicantProfile).count() == 1


def test_playwright_fills_synthetic_form_and_never_submits(tmp_path: Path) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")

    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 synthetic")

    form = tmp_path / "form.html"
    form.write_text(
        """
<!doctype html><html><body>
<form>
  <label for="first_name">First Name *</label>
  <input id="first_name" name="first_name" required>
  <label for="email">Email *</label>
  <input id="email" name="email" type="email" required>
  <label for="phone">Phone</label>
  <input id="phone" name="phone" type="tel">
  <label for="years_experience">Years of Experience</label>
  <select id="years_experience" name="years_experience">
    <option value="">Select...</option>
    <option value="0-2">0-2 years</option>
    <option value="3-5">3-5 years</option>
    <option value="6-10">6-10 years</option>
    <option value="10+">10+ years</option>
  </select>
  <label for="skills">Skills</label>
  <textarea id="skills" name="skills"></textarea>
  <label for="resume">Upload Resume *</label>
  <input id="resume" name="resume" type="file" required>
  <label for="work_authorization">Are you legally authorized to work in the US? *</label>
  <select id="work_authorization" name="work_authorization" required>
    <option value="">Select...</option>
    <option value="yes">Yes</option>
    <option value="no">No</option>
  </select>
  <button type="submit" id="submit_button">Submit Application</button>
</form>
<script>
  window.__submitted = 0;
  document.getElementById('submit_button').addEventListener('click', () => { window.__submitted = 1; });
</script>
</body></html>
        """,
        encoding="utf-8",
    )

    profile = {
        "first_name": "Ada",
        "last_name": "Lovelace",
        "full_name": "Ada Lovelace",
        "email": "ada@example.com",
        "phone": "555-0100",
        "years_experience": 7,
        "skills": "Python, compilers",
        "approved_answers": {},
    }

    try:
        playwright = sync_api.sync_playwright().start()
        browser = playwright.chromium.launch(headless=True)
    except Exception as exc:  # pragma: no cover - depends on local browser install
        pytest.skip(f"Playwright Chromium unavailable: {exc}")

    try:
        page = browser.new_page()
        page.goto(form.as_uri())
        from backend.services.browser_autofill import fill_application_page

        result = fill_application_page(page, profile, str(resume))
        assert page.input_value("#first_name") == "Ada"
        assert page.input_value("#email") == "ada@example.com"
        assert page.input_value("#years_experience") == "6-10"
        assert page.input_value("#skills") == "Python, compilers"
        assert page.input_value("#work_authorization") == ""
        assert page.evaluate("window.__submitted") == 0
        assert result["blockers"]["captcha"] is False
        assert any(item["key"] == "work_authorization" for item in result["sensitive_pending"])
    finally:
        browser.close()
        playwright.stop()


def test_playwright_selects_custom_combobox_without_submit(tmp_path: Path) -> None:
    sync_api = pytest.importorskip("playwright.sync_api")

    form = tmp_path / "combobox.html"
    form.write_text(
        """
<!doctype html><html><body>
<form>
  <label for="country_select">Country *</label>
  <div class="select__value-container">
    <input id="country_select" class="select__input" role="combobox"
           aria-required="true" autocomplete="off">
  </div>
  <div id="listbox" role="listbox" hidden>
    <div role="option" id="react-select-country_select-option-0">United States</div>
    <div role="option" id="react-select-country_select-option-1">Canada</div>
  </div>
  <div id="chosen"></div>
  <button type="submit" id="submit_button">Submit</button>
</form>
<script>
  window.__submitted = 0;
  document.getElementById('submit_button').addEventListener('click', () => {
    window.__submitted = 1;
  });
  const input = document.getElementById('country_select');
  const listbox = document.getElementById('listbox');
  input.addEventListener('click', () => { listbox.hidden = false; });
  for (const option of document.querySelectorAll('[role="option"]')) {
    option.addEventListener('click', () => {
      const box = input.closest('.select__value-container');
      box.classList.add('select__value-container--has-value');
      const shown = document.createElement('div');
      shown.className = 'select__single-value';
      shown.textContent = option.textContent;
      box.appendChild(shown);
      input.value = '';
      listbox.hidden = true;
      document.getElementById('chosen').textContent = option.textContent;
    });
  }
</script>
</body></html>
        """,
        encoding="utf-8",
    )

    try:
        playwright = sync_api.sync_playwright().start()
        browser = playwright.chromium.launch(headless=True)
    except Exception as exc:  # pragma: no cover - depends on local browser install
        pytest.skip(f"Playwright Chromium unavailable: {exc}")

    try:
        page = browser.new_page()
        page.goto(form.as_uri())
        from backend.services.browser_autofill import fill_application_page

        profile = {"country": "United States", "approved_answers": {}}
        result = fill_application_page(page, profile, None)
        assert len(result["filled"]) == 1
        assert result["filled"][0]["kind"] == "combobox"
        assert result["missing_required"] == []
        assert result["skipped"] == []
        assert page.locator("#chosen").inner_text() == "United States"
        assert page.evaluate("window.__submitted") == 0
    finally:
        browser.close()
        playwright.stop()
