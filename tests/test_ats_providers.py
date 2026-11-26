"""Offline tests for ATS providers, discovery, filters, and sync persistence.

Every provider test reads a captured public response from
``tests/fixtures/ats``; no network is used.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from backend.config.settings import Settings
from backend.providers.ats import PROVIDERS, TIER1_ATS, TIER2_ATS, CompanyConfig, get_provider
from backend.providers.ats import discovery
from backend.providers.ats.discovery import detect_html, detect_url, discover_url
from backend.services import ats_sync
from backend.services.ats_sync import Filters, load_companies, load_filters, sync_companies

FIXTURES = Path(__file__).parent / "fixtures" / "ats"


class FixtureClient:
    """Minimal stand-in for ``AtsHttpClient`` backed by captured responses."""

    def __init__(self, payload=None, text: str | None = None, robots: str = "") -> None:
        self.payload = payload
        self.text = text
        self.robots = robots
        self.last_cache_hit = False
        self.last_stale_cache = False
        self.requests: list[str] = []

    def get_text(self, url: str, headers=None) -> str:
        self.requests.append(url)
        if url.endswith("/robots.txt"):
            return self.robots
        if self.text is not None:
            return self.text
        return json.dumps(self.payload)

    def get_json(self, url: str, headers=None):
        self.requests.append(url)
        if self.payload is not None:
            return self.payload
        return json.loads(self.text or "{}")

    def post_json(self, url: str, body, headers=None):
        self.requests.append(url)
        if self.payload is not None:
            return self.payload
        return json.loads(self.text or "{}")


def _fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


TIER1_CASES = [
    ("greenhouse", "greenhouse.json", "gitlab", "Applied AI Engineer, Enterprise AI"),
    ("lever", "lever.json", "spotify", "Account Executive - Commercial, Spotify Technology"),
    ("ashby", "ashby.json", "linear", "Senior / Staff Fullstack Engineer"),
    (
        "smartrecruiters",
        "smartrecruiters.json",
        "CERN",
        "Particle Detector Production Physicist (EP-NU-2026-184-GRAP)",
    ),
    ("workable", "workable.json", "lago-1", "Amazon Brand Manager"),
    ("workday", "workday.json", "nvidia@nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite", "Power Architecture Engineer"),
    ("recruitee", "recruitee.json", "heim", "Registered Nurse (RGN) | Private Clinic & Postoperative Patient Support"),
    ("bamboohr", "bamboohr.json", "conetec", "Driller's Assistant (Assistant Field Operator)"),
    ("breezy", "breezy.json", "matroid", "Deep Learning Engineer, Multimodal Vision Platform"),
    ("teamtailor", "teamtailor.json", "storytel", "Senior Data Engineer"),
    ("personio", "personio.xml", "personio", "[Sharin - Test]"),
    ("oracle_orc", "oracle_orc.json", "eeho.fa.us2.oraclecloud.com@CX_1001", "Lead Principal Platform Software Engineer"),
]


@pytest.mark.parametrize("ats,fixture,board,expected_title", TIER1_CASES)
def test_tier1_provider_parses_fixture(ats, fixture, board, expected_title):
    if fixture.endswith(".xml"):
        client = FixtureClient(text=(FIXTURES / fixture).read_text(encoding="utf-8"))
    else:
        client = FixtureClient(payload=_fixture(fixture))
    company = CompanyConfig(name="Test Co", slug="test-co", ats=ats, board=board)
    records = get_provider(ats).fetch(company, client, limit=10)
    assert records, f"{ats} produced no records"
    assert records[0].title == expected_title
    assert records[0].ats == ats
    assert records[0].ats_job_id
    assert len(records[0].fingerprint) == 40
    assert records[0].company_slug == "test-co"


def test_registry_contains_all_tiers():
    for ats in TIER1_ATS + TIER2_ATS:
        assert ats in PROVIDERS
        assert PROVIDERS[ats].ats == ats


def test_tier1_provider_files_stay_under_line_limit():
    root = Path(__file__).parents[1] / "backend" / "providers" / "ats"
    for ats in TIER1_ATS:
        lines = (root / f"{ats}.py").read_text(encoding="utf-8").splitlines()
        assert len(lines) < 150, f"{ats}.py has {len(lines)} lines"


def test_unknown_provider_raises():
    with pytest.raises(ValueError):
        get_provider("not-a-real-ats")


def test_detect_url_greenhouse():
    result = detect_url("https://boards.greenhouse.io/gitlab")
    assert result is not None
    assert (result.ats, result.board) == ("greenhouse", "gitlab")


def test_detect_url_workday():
    result = detect_url("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite")
    assert result is not None
    assert result.ats == "workday"
    assert result.board.startswith("nvidia@nvidia.wd5.myworkdayjobs.com/")


def test_detect_url_oracle():
    result = detect_url(
        "https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001"
    )
    assert result is not None
    assert result.ats == "oracle_orc"
    assert result.board == "eeho.fa.us2.oraclecloud.com@CX_1001"


def test_detect_html_finds_embedded_lever_board():
    html = '<a href="https://jobs.lever.co/acme">Jobs</a>'
    result = detect_html(html, "https://acme.example/careers")
    assert result is not None
    assert (result.ats, result.board) == ("lever", "acme")
    assert result.confidence == "likely"


def test_discover_respects_robots_disallow():
    client = FixtureClient(robots="User-agent: *\nDisallow: /private\n")
    result = discover_url("https://example.com/private/careers", client)
    assert result.found is False
    assert "robots.txt" in result.notes
    assert not any("/private" in url for url in client.requests if not url.endswith("robots.txt"))


def test_discover_url_scans_html():
    html = '<html><body><a href="https://jobs.ashbyhq.com/linear">Open roles</a></body></html>'
    client = FixtureClient(text=html, robots="")
    result = discover_url("https://linear.app/careers", client)
    assert result.found
    assert (result.ats, result.board) == ("ashby", "linear")


def test_filters_include_and_exclude():
    filters = Filters(
        include_titles=["security"],
        exclude_titles=["manager"],
        exclude_locations=["india"],
        remote_only=True,
    )
    from backend.providers.ats.base import JobRecord

    match = JobRecord(
        company="X", company_slug="x", ats="greenhouse", ats_job_id="1",
        title="Security Engineer", location="Remote", remote=True,
    )
    excluded_title = JobRecord(
        company="X", company_slug="x", ats="greenhouse", ats_job_id="2",
        title="Security Manager", location="Remote", remote=True,
    )
    excluded_location = JobRecord(
        company="X", company_slug="x", ats="greenhouse", ats_job_id="3",
        title="Security Engineer", location="India", remote=True,
    )
    assert filters.matches(match)
    assert not filters.matches(excluded_title)
    assert not filters.matches(excluded_location)


def test_companies_and_filters_yaml_load():
    root = Path(__file__).parents[1]
    companies = load_companies(root / "companies.yaml")
    filters = load_filters(root / "filters.yaml")
    assert len(companies) > 40
    assert filters.include_titles
    assert filters.exclude_titles


def test_sync_persists_and_detects_closed(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        environment="test",
        data_dir=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'job_app.db').as_posix()}",
        ats_cache_dir=tmp_path / "cache",
        ats_out_dir=tmp_path / "out",
        ats_min_interval_seconds=0,
    )
    company = CompanyConfig(name="GitLab", slug="gitlab", ats="greenhouse", board="gitlab")
    payload = _fixture("greenhouse.json")

    client = FixtureClient(payload=payload)
    monkeypatch.setattr(ats_sync, "AtsHttpClient", lambda **kwargs: client)

    first = sync_companies(
        settings,
        [company],
        Filters(include_titles=["engineer"]),
        out_dir=tmp_path / "out",
        log=None,
    )
    assert first[0].status == "ok"
    assert first[0].jobs_total == len(payload["jobs"])
    assert first[0].new == len(payload["jobs"])
    assert (tmp_path / "out" / "new.jsonl").read_text(encoding="utf-8").count("\n") == len(payload["jobs"])

    second = sync_companies(
        settings,
        [company],
        Filters(),
        out_dir=tmp_path / "out",
        log=None,
    )
    assert second[0].new == 0
    assert second[0].closed == 0

    # One posting disappears from a non-empty fetch: it must be closed.
    smaller = {"jobs": payload["jobs"][:1]}
    client.payload = smaller
    third = sync_companies(
        settings,
        [company],
        Filters(),
        out_dir=tmp_path / "out",
        log=None,
    )
    assert third[0].closed == len(payload["jobs"]) - 1
    closed_lines = (tmp_path / "out" / "closed.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(closed_lines) == len(payload["jobs"]) - 1
    assert json.loads(closed_lines[0])["is_open"] is False


def test_sync_isolates_provider_errors(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        environment="test",
        data_dir=tmp_path / "data",
        database_url=f"sqlite:///{(tmp_path / 'data' / 'job_app.db').as_posix()}",
        ats_cache_dir=tmp_path / "cache",
        ats_out_dir=tmp_path / "out",
        ats_min_interval_seconds=0,
    )

    def boom(**kwargs):
        raise RuntimeError("network down")

    class BoomProvider:
        ats = "greenhouse"

        def fetch(self, company, client, limit=100):
            raise RuntimeError("network down")

    monkeypatch.setattr(ats_sync, "AtsHttpClient", lambda **kwargs: FixtureClient(payload={"jobs": []}))
    monkeypatch.setattr(ats_sync, "get_provider", lambda ats: BoomProvider())
    results = sync_companies(
        settings,
        [CompanyConfig(name="Broken", slug="broken", ats="greenhouse", board="broken")],
        Filters(),
        out_dir=tmp_path / "out",
    )
    assert results[0].status == "error"
    assert "network down" in results[0].notes


def test_report_rendering_has_required_columns():
    from backend.services.ats_sync import CompanySyncResult, render_report

    report = render_report(
        [CompanySyncResult(company="GitLab", ats="greenhouse", board="gitlab", status="ok", jobs_total=3, jobs_matching=1)]
    )
    assert "| company | ats | board | status | jobs_total | jobs_matching | notes |" in report
    assert "| GitLab | greenhouse | gitlab | ok | 3 | 1 |" in report
