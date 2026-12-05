"""Scraper-side policy tests for ``scripts/fresh_remote_search.py``.

Exercises the pure helpers that decide remoteness, geography, age, and the
honest date cells written to the CSV.  Network access is never touched.
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fresh_remote_search as search  # noqa: E402
from backend.providers.job_sources import JobPosting  # noqa: E402

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def posting(**overrides) -> JobPosting:
    base = {
        "source": "greenhouse:acme",
        "title": "Security Engineer",
        "company": "Acme",
        "url": "https://boards.example.com/acme/jobs/1",
        "location": "Remote - US",
        "remote": True,
        "posted_at": NOW,
    }
    base.update(overrides)
    return JobPosting(**base)


class TestRemoteVerdict:
    def test_structured_remote_flag_is_authoritative(self):
        assert search._remote_verdict(posting(remote=True))[0] is True

    def test_hybrid_location_is_rejected_even_with_remote_flag(self):
        is_remote, reason = search._remote_verdict(
            posting(remote=True, location="Remote - Hybrid, US")
        )
        assert is_remote is False
        assert reason == "hybrid"

    def test_onsite_workplace_type_is_rejected(self):
        assert search._remote_verdict(posting(remote=True, workplace_type="Onsite"))[0] is False

    def test_remote_in_description_does_not_count(self):
        candidate = posting(
            remote=False,
            location="Austin, TX",
            description="You may occasionally work remotely.",
        )
        assert search._remote_verdict(candidate)[0] is False

    def test_remote_in_location_counts_without_a_flag(self):
        assert search._remote_verdict(posting(remote=False, location="US - Remote"))[0] is True


class TestRemoteLabel:
    def test_structured_values_win(self):
        assert search._remote_label(posting(remote=True)) == "Remote"
        assert search._remote_label(posting(workplace_type="Hybrid")) == "Hybrid"
        assert search._remote_label(posting(workplace_type="Onsite")) == "On-site"

    def test_location_only_remote_is_labelled_honestly(self):
        candidate = posting(remote=False, location="Remote - US")
        assert search._remote_label(candidate) == "Remote (location text)"

    def test_unlabelled_row_is_not_called_remote(self):
        candidate = posting(remote=False, location="Austin, TX")
        assert search._remote_label(candidate) == "Not specified"


class TestGeographyVerdict:
    def test_us_location_passes(self):
        assert search._geo_verdict(posting(location="US, CA, Remote"))[0] == "us"

    def test_non_us_marker_loses_even_when_us_is_listed(self):
        assert search._geo_verdict(posting(location="Remote (US or Canada)"))[0] == "not_us"

    def test_ambiguous_location_without_evidence_is_unverified(self):
        assert search._geo_verdict(posting(location="Remote", description=""))[0] == "unverified"

    def test_facet_country_verifies_an_uninformative_location(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="5 Locations",
            remote=True,
            geo_country="US",
        )
        verdict, reason = search._geo_verdict(candidate)
        assert verdict == "us"
        assert "facet" in reason

    def test_non_us_text_still_beats_the_facet(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="5 Locations | Toronto, Canada",
            remote=True,
            geo_country="US",
        )
        assert search._geo_verdict(candidate)[0] == "not_us"

    def test_description_can_confirm_us_eligibility(self):
        verdict, _ = search._geo_verdict(
            posting(location="Remote", description="Open to candidates in the United States.")
        )
        assert verdict == "us"


class TestAgeComparison:
    def test_relative_workday_labels_are_conservative(self):
        workday = posting(
            source="workday:nvidia",
            company="nvidia",
            date_precision="day (relative Workday label)",
        )
        assert search._age_exceeded(workday, 72.0, 336.0) is False
        assert search._age_exceeded(workday, 336.0, 336.0) is True

    def test_exact_timestamps_use_strict_greater_than(self):
        exact = posting(date_precision="exact (source publication timestamp)")
        assert search._age_exceeded(exact, 72.0, 72.0) is False
        assert search._age_exceeded(exact, 72.1, 72.0) is True

    @pytest.mark.parametrize(
        ("source", "company", "expected"),
        [
            ("greenhouse:acme", "Acme", 72.0),
            ("workday:nvidia", "nvidia", 336.0),
            ("ashby:nvidia", "NVIDIA", 336.0),
        ],
    )
    def test_per_source_windows(self, source, company, expected):
        candidate = posting(source=source, company=company)
        assert search._max_age_for(candidate, {"nvidia": 336.0}) == expected


class TestDateCells:
    def test_exact_timestamp_is_reported_to_the_minute(self):
        value, precision = search._date_cells(
            posting(
                posted_at=datetime(2026, 11, 18, 9, 30, tzinfo=timezone.utc),
                date_precision="exact (source publication timestamp)",
            )
        )
        assert value == "2026-11-18 09:30 UTC"
        assert precision.startswith("exact")

    def test_workday_relative_label_is_labelled_approximate(self):
        value, precision = search._date_cells(
            posting(
                source="workday:nvidia",
                posted_at=datetime(2026, 11, 17, tzinfo=timezone.utc),
                date_precision="day (relative Workday label)",
            )
        )
        assert value == "2026-11-17 (approx)"
        assert "relative" in precision

    def test_workday_explicit_start_date_wins(self):
        value, precision = search._date_cells(
            posting(
                source="workday:nvidia",
                posted_at=datetime(2026, 11, 18, tzinfo=timezone.utc),
                date_precision="day (explicit Workday start date)",
            )
        )
        assert value == "2026-11-18 (posting start date)"
        assert "explicit" in precision

    def test_missing_date_is_honest(self):
        assert search._date_cells(posting(posted_at=None)) == ("", "unavailable")


class TestSeniorityExtras:
    def test_shared_policy_plus_cli_terms(self):
        assert search._seniority_excluded("Engineering Manager", set())
        assert search._seniority_excluded("Security Architect", {"architect"})
        assert not search._seniority_excluded("Security Engineer II", set())


class TestDetailRevalidation:
    """Detail data is re-checked after enrichment, never trusted blindly."""

    def test_non_us_detail_location_disqualifies_a_facet_verified_row(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="5 Locations | Toronto, Canada",
            geo_country="US",
            detail_enriched=True,
        )
        disqualified, reason = search._detail_disqualifies(candidate, NOW, {})
        assert disqualified is True
        assert reason == "detail_location_not_us"

    def test_us_detail_location_keeps_the_row(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="US, CA, Remote | US, TX, Austin",
            geo_country="US",
            detail_enriched=True,
        )
        assert search._detail_disqualifies(candidate, NOW, {}) == (False, "")

    def test_explicit_start_date_outside_the_window_disqualifies_the_row(self):
        candidate = posting(
            source="workday:intel",
            company="intel",
            location="US, CA, Remote",
            geo_country="US",
            detail_enriched=True,
            posted_at=NOW - timedelta(days=10),
            date_precision="day (explicit Workday start date)",
        )
        disqualified, reason = search._detail_disqualifies(candidate, NOW, {})
        assert disqualified is True
        assert reason == "detail_date_outside_window"

    def test_nvidia_extended_window_keeps_a_ten_day_old_row(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="US, CA, Remote",
            geo_country="US",
            detail_enriched=True,
            posted_at=NOW - timedelta(days=10),
            date_precision="day (explicit Workday start date)",
        )
        assert search._detail_disqualifies(candidate, NOW, {"nvidia": 336.0}) == (False, "")

    def test_unenriched_row_is_not_rechecked(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="5 Locations",
            geo_country="US",
        )
        assert search._detail_disqualifies(candidate, NOW, {}) == (False, "")


class TestStructuredErrors:
    def test_platform_errors_are_flattened_with_platform_names(self):
        report = {
            "workday": {
                "errors": [
                    {
                        "endpoint": "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/X/job/JR1",
                        "employer": "nvidia",
                        "status": 429,
                        "page": None,
                        "retries": 1,
                        "recoverable": True,
                    }
                ]
            },
            "greenhouse": {"errors": []},
        }
        flat = search._structured_errors(report)
        assert len(flat) == 1
        assert flat[0]["platform"] == "workday"
        assert flat[0]["status"] == 429
        assert flat[0]["recoverable"] is True


class TestExtendedAuditEntry:
    def test_entry_persists_the_extended_flag_and_window(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="US, CA, Remote",
            posted_at=datetime(2026, 11, 14, 12, 0, tzinfo=timezone.utc),
            extended_lookback=True,
        )
        entry = search._extended_job_entry(candidate, NOW, {"nvidia": 336.0})
        assert entry["extended_lookback"] is True
        assert entry["max_age_hours"] == 336.0
        assert entry["age_hours"] == 96.0
        assert entry["company"] == "nvidia"


class TestDedupeGuard:
    """Tier-3 matching must not merge distinct requisitions."""

    def _indexes(self):
        return {}, {}, {}, {}

    def test_empty_or_placeholder_location_skips_tier_three(self):
        by_job_id, by_url, by_ct, tiers = self._indexes()
        first = posting(
            source="greenhouse:acme",
            company="Acme",
            title="Security Engineer",
            location="",
            job_id="1",
            url="https://boards.example.com/acme/jobs/1",
        )
        search._dedupe_remember(first, by_job_id, by_url, by_ct)
        second = posting(
            source="greenhouse:acme",
            company="Acme",
            title="Security Engineer",
            location="",
            job_id="2",
            url="https://boards.example.com/acme/jobs/2",
        )
        existing, _tier = search._dedupe_existing(
            second, by_job_id, by_url, by_ct, tiers
        )
        assert existing is None
        assert tiers["skipped_tier3_uninformative"] == 1

    def test_distinct_job_ids_do_not_merge_on_title_and_location(self):
        by_job_id, by_url, by_ct, tiers = self._indexes()
        first = posting(job_id="1", url="https://boards.example.com/acme/jobs/1")
        search._dedupe_remember(first, by_job_id, by_url, by_ct)
        second = posting(job_id="2", url="https://boards.example.com/acme/jobs/2")
        existing, _tier = search._dedupe_existing(
            second, by_job_id, by_url, by_ct, tiers
        )
        assert existing is None
        assert tiers["skipped_tier3_distinct_job_id"] == 1

    def test_same_job_id_still_merges(self):
        by_job_id, by_url, by_ct, tiers = self._indexes()
        first = posting(job_id="1", url="https://boards.example.com/acme/jobs/1")
        search._dedupe_remember(first, by_job_id, by_url, by_ct)
        duplicate = posting(
            job_id="1",
            url="https://boards.example.com/acme/jobs/1-apply",
            title="Different Title",
        )
        existing, tier = search._dedupe_existing(
            duplicate, by_job_id, by_url, by_ct, tiers
        )
        assert existing is first
        assert tier == "by_job_id"


class TestStatusVocabulary:
    def test_greenhouse_is_not_truncated_by_a_large_total(self):
        # Greenhouse caps per board, not per platform.
        assert search._platform_truncation_reason("greenhouse", 8115) == ""

    def test_lever_and_ashby_report_a_platform_cap(self):
        cap = search.LIMIT_PER_SOURCE
        assert search._platform_truncation_reason("lever", cap).startswith(
            "LIMIT_PER_SOURCE"
        )
        assert search._platform_truncation_reason("ashby", cap).startswith(
            "LIMIT_PER_SOURCE"
        )
        assert search._platform_truncation_reason("ashby", cap - 1) == ""

    def test_truncation_is_its_own_non_healthy_status(self):
        stats = search.SourceStats(platform="greenhouse")
        stats.attempted_targets = 1
        stats.requests_ok = 1
        stats.discovered = 10
        stats.parsed = 10
        stats.saved = 2
        stats.truncated = True
        stats.truncation_reason = "LIMIT_PER_SOURCE=5 reached"
        assert stats.status == "truncated"
        payload = stats.as_dict()
        assert payload["truncated"] is True
        assert payload["truncation_reason"].startswith("LIMIT_PER_SOURCE")

    def test_errors_still_read_as_degraded(self):
        stats = search.SourceStats(platform="greenhouse")
        stats.attempted_targets = 2
        stats.requests_ok = 1
        stats.requests_failed = 1
        stats.discovered = 3
        stats.parsed = 2
        stats.saved = 1
        stats.truncated = True
        assert stats.status == "degraded"


class TestDetailRemoteRevalidation:
    def test_detail_that_drops_remote_status_is_rejected(self):
        candidate = posting(
            source="workday:nvidia",
            company="nvidia",
            location="US, CA, Remote",
            geo_country="US",
            detail_enriched=True,
        )
        # The enriched detail location is US but on-site; remoteness is now
        # re-checked after enrichment rather than trusted from the listing.
        candidate.location = "US, CA, Santa Clara"
        candidate.workplace_type = "Onsite"
        disqualified, reason = search._detail_disqualifies(candidate, NOW, {})
        assert disqualified is True
        assert reason == "detail_not_remote"
