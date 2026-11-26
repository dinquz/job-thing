"""Dashboard policy tests.

The board must agree with the scraper: strict US-only, management titles
hidden, publication age bucketed with the shared policy, NVIDIA's extended
14-day window honoured, and duplicate exports collapsed.
"""

from __future__ import annotations

import csv
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DASHBOARD_DIR = PROJECT_ROOT / "dashboard"
if str(DASHBOARD_DIR) not in sys.path:
    sys.path.insert(0, str(DASHBOARD_DIR))

import server  # noqa: E402

HEADER = [
    "Job Title",
    "Company",
    "Location",
    "Geo Verified",
    "Remote Status",
    "Date Posted (UTC)",
    "Date Precision",
    "Source Platform",
    "Employment Type",
    "Salary",
    "Job Description",
    "Direct Application URL",
    "Source Job ID",
    "Extended Lookback",
    "Age (Hours)",
    "Date Label",
]


def _hours_ago(hours: float) -> str:
    moment = datetime.now(timezone.utc) - timedelta(hours=hours)
    return moment.strftime("%Y-%m-%d %H:%M UTC")


def _write_export(data_dir: Path, rows: list[dict], name: str = "verified_remote_72h_test.csv") -> Path:
    exports = data_dir / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    path = exports / name
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        writer.writeheader()
        for row in rows:
            writer.writerow({**{column: "" for column in HEADER}, **row})
    return path


def _write_report(data_dir: Path, report: dict, name: str = "fresh_search_report_test.json") -> Path:
    exports = data_dir / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    path = exports / name
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _job(**overrides) -> dict:
    base = {
        "Job Title": "Security Engineer",
        "Company": "Acme",
        "Location": "Remote - US",
        "Geo Verified": "",
        "Remote Status": "Remote",
        "Date Posted (UTC)": _hours_ago(10),
        "Date Precision": "exact (source publication timestamp)",
        "Source Platform": "greenhouse:acme",
        "Employment Type": "Full time",
        "Salary": "",
        "Job Description": "Build detection tooling for the security team.",
        "Direct Application URL": "https://boards.example.com/acme/jobs/1",
        "Source Job ID": "1",
        "Extended Lookback": "",
        "Age (Hours)": "10.0",
        "Date Label": "",
    }
    base.update(overrides)
    if "Direct Application URL" not in overrides:
        base["Direct Application URL"] = f"https://boards.example.com/acme/jobs/{base['Source Job ID']}"
    return base


class TestParsers:
    def test_export_date_formats_parse(self):
        assert server._parse_posted("2026-11-18 12:00 UTC") is not None
        assert server._parse_posted("2026-11-18 (posting start date)") is not None
        assert server._parse_posted("2026-11-18 (approx)") is not None
        assert server._parse_posted("") is None
        assert server._parse_posted("not a date") is None

    def test_pay_ranges(self):
        assert server._parse_pay("$120,000 - $150,000") == (120_000.0, 150_000.0)
        assert server._parse_pay("$90k - $110k") == (90_000.0, 110_000.0)
        low, high = server._parse_pay("$55/hr")
        assert low == pytest.approx(55 * 2080)
        assert high == pytest.approx(55 * 2080)
        assert server._parse_pay("") == (None, None)
        assert server._parse_pay("N/A") == (None, None)


class TestAgeBuckets:
    def test_buckets_and_nvidia_extended_window(self, tmp_path: Path):
        _write_export(
            tmp_path,
            [
                _job(**{"Job Title": "Fresh Greenhouse", "Date Posted (UTC)": _hours_ago(30), "Source Job ID": "1"}),
                _job(**{"Job Title": "Stale Greenhouse", "Date Posted (UTC)": _hours_ago(100), "Source Job ID": "2"}),
                _job(
                    **{
                        "Job Title": "NVIDIA Security Engineer",
                        "Company": "nvidia",
                        "Source Platform": "workday:nvidia",
                        "Date Posted (UTC)": (datetime.now(timezone.utc) - timedelta(hours=200)).strftime("%Y-%m-%d"),
                        "Date Precision": "day-granularity (Workday relative label)",
                        "Extended Lookback": "yes",
                        "Source Job ID": "JR1",
                    }
                ),
                _job(
                    **{
                        "Job Title": "Ancient NVIDIA Role",
                        "Company": "nvidia",
                        "Source Platform": "workday:nvidia",
                        "Date Posted (UTC)": (datetime.now(timezone.utc) - timedelta(days=20)).strftime("%Y-%m-%d"),
                        "Source Job ID": "JR2",
                    }
                ),
            ],
        )

        payload = server.load_jobs(tmp_path)
        buckets = {job["title"]: job["age_bucket"] for job in payload["jobs"]}

        assert buckets["Fresh Greenhouse"] == "fresh"
        assert buckets["Stale Greenhouse"] == "archived"
        assert buckets["NVIDIA Security Engineer"] == "extended"
        assert buckets["Ancient NVIDIA Role"] == "archived"

        nvidia = next(job for job in payload["jobs"] if job["title"] == "NVIDIA Security Engineer")
        assert nvidia["extended_lookback"] is True
        assert payload["counts"]["fresh"] == 1
        assert payload["counts"]["extended"] == 1
        assert payload["counts"]["archived"] == 2

    def test_report_can_disable_extended_lookback(self, tmp_path: Path):
        _write_export(
            tmp_path,
            [
                _job(
                    **{
                        "Job Title": "NVIDIA Security Engineer",
                        "Company": "nvidia",
                        "Source Platform": "workday:nvidia",
                        "Date Posted (UTC)": _hours_ago(200),
                        "Extended Lookback": "yes",
                        "Source Job ID": "JR1",
                    }
                )
            ],
        )
        _write_report(
            tmp_path,
            {
                "ran_at_utc": datetime.now(timezone.utc).isoformat(),
                "age_policy": {
                    "default_max_age_hours": 72,
                    "fresh_window_hours": 72,
                    "per_employer_overrides": {},
                    "extended_lookback_enabled": False,
                },
            },
        )

        payload = server.load_jobs(tmp_path)
        job = payload["jobs"][0]
        assert job["age_bucket"] == "archived"
        assert job["extended_lookback"] is False
        assert payload["counts"]["extended"] == 0


class TestStrictFilters:
    def test_non_us_management_and_duplicates_are_hidden(self, tmp_path: Path):
        _write_export(
            tmp_path,
            [
                _job(**{"Job Title": "Security Engineer", "Source Job ID": "a"}),
                _job(**{"Job Title": "Security Engineer (UK)", "Location": "London, UK", "Source Job ID": "b"}),
                _job(
                    **{
                        "Job Title": "Engineering Manager, Security",
                        "Location": "Remote - USA",
                        "Source Job ID": "c",
                    }
                ),
                # Same source id and URL as the first row: duplicate export.
                _job(**{"Job Title": "Security Engineer", "Source Job ID": "a"}),
            ],
        )

        payload = server.load_jobs(tmp_path)
        titles = [job["title"] for job in payload["jobs"]]

        assert titles == ["Security Engineer"]
        assert payload["hidden"]["non_us"] == 1
        assert payload["hidden"]["management_title"] == 1
        assert payload["hidden"]["duplicate"] == 1

    def test_source_facet_can_verify_an_uninformative_location(self, tmp_path: Path):
        _write_export(
            tmp_path,
            [
                _job(
                    **{
                        "Location": "5 Locations",
                        "Geo Verified": "US (source facet)",
                        "Source Job ID": "facet-1",
                    }
                ),
                _job(
                    **{
                        "Location": "5 Locations",
                        "Geo Verified": "",
                        "Source Job ID": "facet-2",
                    }
                ),
            ],
        )
        payload = server.load_jobs(tmp_path)
        assert [job["job_id"] for job in payload["jobs"]] == ["facet-1"]
        assert payload["hidden"]["non_us"] == 1

    def test_duplicate_by_canonical_url_across_runs(self, tmp_path: Path):
        row = _job(**{"Source Job ID": "x", "Direct Application URL": "https://Example.com/jobs/1?utm_source=mail"})
        _write_export(tmp_path, [row], name="run_a.csv")
        renamed = dict(row)
        renamed["Direct Application URL"] = "https://example.com/jobs/1"
        _write_export(tmp_path, [renamed], name="run_b.csv")

        payload = server.load_jobs(tmp_path)
        assert len(payload["jobs"]) == 1
        assert payload["hidden"]["duplicate"] == 1


class TestReportAndHealth:
    def test_report_drives_source_health_and_last_scrape(self, tmp_path: Path):
        _write_export(
            tmp_path,
            [_job(**{"Job Title": "Security Engineer", "Source Platform": "workday:nvidia", "Company": "nvidia"})],
        )
        ran_at = datetime.now(timezone.utc).isoformat()
        _write_report(
            tmp_path,
            {
                "schema_version": 2,
                "ran_at_utc": ran_at,
                "totals": {"saved": 1, "fresh": 1},
                "source_health": [
                    {
                        "source": "workday",
                        "status": "healthy",
                        "attempted": 1,
                        "discovered": 364,
                        "parsed": 200,
                        "saved": 1,
                        "errors": 0,
                    }
                ],
                "per_source": {
                    "greenhouse": {
                        "status": "degraded",
                        "attempted_targets": 2,
                        "discovered": 10,
                        "parsed": 5,
                        "saved": 0,
                        "errors": [{"url": "https://boards-api.greenhouse.io/x", "status": 503}],
                    }
                },
                "age_policy": {
                    "default_max_age_hours": 72,
                    "per_employer_overrides": {"nvidia": 336},
                },
                "workday_tenants": {
                    "nvidia": {"raw_rows": 364, "total_reported": 364, "pages": 20}
                },
                "errors": ["greenhouse: board timeout"],
                "limitations": ["Coverage is limited to configured boards."],
            },
        )

        payload = server.load_jobs(tmp_path)
        health = {row["source"]: row for row in payload["source_health"]}

        assert list(health) == ["workday", "greenhouse", "lever", "ashby"]
        assert health["workday"]["status"] == "healthy"
        assert health["workday"]["discovered"] == 364
        assert health["workday"]["tenants"]["nvidia"]["total_reported"] == 364
        assert health["workday"]["note"]
        assert health["greenhouse"]["status"] == "degraded"
        assert health["greenhouse"]["errors"] == 1
        assert health["lever"]["saved"] == 0
        assert payload["last_scrape"] == ran_at
        assert payload["report"]["ran_at_utc"] == ran_at
        assert payload["report"]["errors"] == ["greenhouse: board timeout"]

    def test_rate_limited_status_has_a_clear_note(self, tmp_path: Path):
        _write_export(tmp_path, [_job()])
        _write_report(
            tmp_path,
            {
                "ran_at_utc": datetime.now(timezone.utc).isoformat(),
                "source_health": [
                    {
                        "source": "ashby",
                        "status": "rate_limited",
                        "attempted": 21,
                        "discovered": 0,
                        "parsed": 0,
                        "saved": 0,
                        "errors": 0,
                        "skipped": 18,
                    }
                ],
            },
        )
        payload = server.load_jobs(tmp_path)
        row = next(r for r in payload["source_health"] if r["source"] == "ashby")
        assert row["status"] == "rate_limited"
        assert "throttled" in row["note"]
        assert row["skipped"] == 18

    def test_missing_report_marks_sources_unknown(self, tmp_path: Path):
        _write_export(tmp_path, [_job()])
        payload = server.load_jobs(tmp_path)
        assert all(row["status"] == "unknown" for row in payload["source_health"])
        assert payload["report"] is None
        assert payload["last_scrape"] is not None


class TestProfileEditorWiring:
    """The board's My profile button must open the shared editable form."""

    def test_board_has_profile_button_and_modal(self):
        html = (DASHBOARD_DIR / "index.html").read_text(encoding="utf-8")
        assert 'id="profile-open"' in html
        assert 'id="profile-modal"' in html
        assert 'id="profile-modal-body"' in html
        assert 'id="board-error"' in html
        assert 'id="error"' not in html  # avoids colliding with the injected profile form
        assert html.index("/profile-form.js") < html.index("/app.js")

    def test_profile_form_is_shared(self):
        shared = (DASHBOARD_DIR / "profile-form.js").read_text(encoding="utf-8")
        assert "window.LJAProfileForm" in shared
        assert "function mount(" in shared

        standalone = (DASHBOARD_DIR / "profile.js").read_text(encoding="utf-8")
        assert "LJAProfileForm.mount(document)" in standalone

        page = (DASHBOARD_DIR / "profile.html").read_text(encoding="utf-8")
        assert 'id="profile-form"' in page
        assert page.index("/profile-form.js") < page.index("/profile.js")

    def test_board_script_mounts_shared_form(self):
        script = (DASHBOARD_DIR / "app.js").read_text(encoding="utf-8")
        assert "openProfileModal" in script
        assert "LJAProfileForm.mount(ui.profileModalBody" in script
        assert '"/profile-form.js"' in (DASHBOARD_DIR / "server.py").read_text(encoding="utf-8")
