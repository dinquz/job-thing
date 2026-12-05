"""Tests for the job scraper: age window, US-only geo, matching, CSV export.

All HTTP traffic is mocked; no test touches the network or the real
``data/job_app.db``.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.providers.job_sources import (
    GreenhouseSource,
    JobPosting,
    _parse_datetime,
)
from backend.services.geo import classify_location, is_us_based
from backend.services.job_scraper import (
    CSV_COLUMNS,
    SearchProfile,
    SeenStore,
    _is_remote,
    build_search_profile,
    compute_match,
    filter_and_rank,
    run_scrape,
    write_csv,
)
from backend.database.models import Candidate


NOW = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def no_politeness_delays(monkeypatch):
    """Tests must not sleep: zero out provider pacing and backoff."""
    from backend.providers import job_sources

    monkeypatch.setattr(job_sources, "REQUEST_DELAY_RANGE", (0.0, 0.0))


def _posting(
    title: str = "Software Engineer",
    company: str = "ExampleCorp",
    url: str = "https://example.com/job/1",
    hours_ago: float | None = 30.0,  # inside the default 24-72h window
    description: str = "We build things.",
    tags: list[str] | None = None,
    source: str = "test",
    location: str = "New York, NY",  # verifiably US by default
    remote: bool = False,
    job_id: str = "",
    employment_type: str = "",
    date_kind: str = "posted",
) -> JobPosting:
    return JobPosting(
        source=source,
        title=title,
        company=company,
        url=url,
        location=location,
        remote=remote,
        posted_at=NOW - timedelta(hours=hours_ago) if hours_ago is not None else None,
        date_kind=date_kind,
        description=description,
        tags=tags or [],
        job_id=job_id,
        employment_type=employment_type,
    )


# Security-flavored profile for a security-track resume. "Security
# Engineer"-style titles hit the role rubric; python/fastapi are skills.
PROFILE = SearchProfile(role_keywords=["security"], skill_keywords=["python", "fastapi"])


class TestComputeMatch:
    """The absolute, cross-run-consistent match rubric."""

    def test_title_aligned_with_all_skills_is_100(self):
        posting = _posting(title="Security Engineer", description="python and fastapi required")
        percent, matched, explanation = compute_match(posting, PROFILE)
        assert percent == 100  # 60 (title) + 40 (2/2 skills)
        assert "python" in matched and "fastapi" in matched
        assert "title matches target security role" in explanation

    def test_title_aligned_with_no_skills_still_60(self):
        # The title alone establishes meaningful alignment; skills refine
        # the score upward. Verified live: Coinbase "Product Security
        # Engineer, Offensive Security" used to miss the bar at 55.
        posting = _posting(title="Product Security Engineer, Offensive Security", description="build tooling")
        percent, _, explanation = compute_match(posting, PROFILE)
        assert percent == 60
        assert "title matches target security role" in explanation

    def test_description_only_role_alignment_caps_at_30(self):
        posting = _posting(title="Software Engineer", description="join our security team; python, fastapi")
        percent, _, explanation = compute_match(posting, PROFILE)
        assert percent == 30  # capped: a non-security title can never cross 60
        assert percent < 60
        assert "description indicates a target security role" in explanation

    def test_single_unrelated_keyword_cannot_reach_60(self):
        # "python" appears but the role is not security-aligned.
        posting = _posting(title="Data Entry Clerk", description="know python")
        percent, _, _ = compute_match(posting, PROFILE)
        assert percent < 60

    def test_security_title_alone_is_exactly_60(self):
        posting = _posting(title="Security Engineer", description="no skills mentioned here")
        percent, _, _ = compute_match(posting, PROFILE)
        assert percent == 60

    def test_score_is_absolute_not_batch_relative(self):
        """Same posting must score identically regardless of batchmates."""
        target = _posting(title="Security Engineer", description="python")
        strong_batch = [target, _posting(title="Security Engineer", description="python fastapi")]
        weak_batch = [target, _posting(title="Chef", description="cooking")]
        strong_pct = filter_and_rank(strong_batch, PROFILE, now=NOW, min_match_percent=0)[0][0][1]
        weak_pct = filter_and_rank(weak_batch, PROFILE, now=NOW, min_match_percent=0)[0][0][1]
        assert strong_pct == weak_pct == 80  # 60 title + 20 (1 of 2 skills)

    def test_empty_profile_scores_zero(self):
        percent, matched, explanation = compute_match(_posting(), SearchProfile())
        assert percent == 0 and matched == []
        assert "No candidate profile" in explanation


class TestAgeWindow:
    """Postings up to 72 hours old, from just-posted onward."""

    def test_just_posted_included(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=0.01)], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["too_young"] == 0

    def test_23_hour_old_posting_included(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=23)], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1

    def test_24_hour_old_posting_included(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=24)], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["too_young"] == 0

    def test_48_hour_old_posting_included(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=48)], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1

    def test_72_hour_old_posting_included(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=72)], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["too_old"] == 0

    def test_73_hour_old_posting_excluded(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=73)], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["too_old"] == 1

    def test_too_young_with_explicit_min_age(self):
        # A minimum age is still available when wanted (e.g. skip jobs
        # published seconds ago to let employers finish editing them).
        ranked, stats = filter_and_rank(
            [_posting(hours_ago=5)], PROFILE, now=NOW, min_match_percent=0, min_age_hours=8,
        )
        assert ranked == []
        assert stats["too_young"] == 1

    def test_window_is_configurable(self):
        ranked, _ = filter_and_rank(
            [_posting(hours_ago=5, url="https://x.com/5h"), _posting(hours_ago=90, url="https://x.com/90h")],
            PROFILE, now=NOW, min_match_percent=0, min_age_hours=2, max_age_hours=96,
        )
        assert len(ranked) == 2

    def test_posting_with_no_date_excluded(self):
        ranked, stats = filter_and_rank([_posting(hours_ago=None)], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["no_date"] == 1

    def test_future_timestamp_treated_as_just_posted(self):
        # Clock skew: a source publishing "tomorrow" is clamped to now,
        # which is inside the default 0-72h window -> included.
        future = _posting(hours_ago=-2)
        ranked, stats = filter_and_rank([future], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["too_young"] == 0


class TestGeography:
    """Strict US-only filtering, driven by the posting's own text."""

    def test_us_remote_included(self):
        posting = _posting(location="Remote â€” US", remote=True)
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["not_us"] == 0

    def test_us_hybrid_included(self):
        posting = _posting(location="Hybrid â€” Austin, TX")
        ranked, _ = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1

    def test_us_onsite_included(self):
        posting = _posting(location="San Francisco, CA, United States")
        ranked, _ = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1

    def test_remote_us_or_canada_included(self):
        # US eligibility is explicitly established alongside Canada.
        posting = _posting(location="Remote â€” US or Canada", remote=True)
        ranked, _ = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1

    def test_international_onsite_excluded(self):
        posting = _posting(location="London, UK")
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["not_us"] == 1

    def test_international_remote_excluded(self):
        posting = _posting(location="Remote â€” Toronto, Canada", remote=True)
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["not_us"] == 1

    def test_worldwide_remote_excluded(self):
        # Worldwide never establishes US eligibility.
        posting = _posting(location="Remote â€” Worldwide", remote=True)
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["not_us"] == 1

    def test_missing_location_excluded(self):
        posting = _posting(location="", remote=False)
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["not_us"] == 1

    def test_bare_remote_without_region_excluded(self):
        posting = _posting(location="Remote", remote=True)
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["not_us"] == 1

    def test_us_only_can_be_disabled(self):
        posting = _posting(location="London, UK")
        ranked, _ = filter_and_rank(
            [posting], PROFILE, now=NOW, min_match_percent=0, us_only=False,
        )
        assert len(ranked) == 1


class TestGeoClassifier:
    """Unit tests for the location classifier itself."""

    @pytest.mark.parametrize(
        "location,remote,expected",
        [
            ("New York, NY", False, "us"),
            ("Austin, TX", False, "us"),
            ("US, CA, Santa Clara", False, "us"),
            ("Washington, DC", False, "us"),
            ("Remote â€” United States", True, "us"),
            ("Remote â€” US or Canada", True, "us"),
            ("London, UK", False, "international"),
            ("Toronto, Canada", True, "international"),
            ("Berlin, Germany", False, "international"),
            ("Bengaluru, India", False, "international"),
            ("Remote â€” Europe", True, "international"),
            ("Remote â€” Worldwide", True, "ambiguous"),
            ("Remote â€” North America", True, "ambiguous"),  # US not explicit
            ("Remote", True, "ambiguous"),
            ("", False, "ambiguous"),
            ("Hybrid", False, "ambiguous"),
        ],
    )
    def test_classification(self, location, remote, expected):
        assert classify_location(location, remote) == expected

    def test_us_marker_never_matches_inside_words(self):
        # "us" as a bare substring would wrongly match Rust/Russia.
        assert not is_us_based("Rust developer", True)
        assert not is_us_based("", True, title="Fraud analyst")  # "usa"? no â€” "us" in "Fraud"? no; sanity

    def test_ambiguous_state_codes_not_matched(self):
        # "IN" alone must not mean Indiana; "DE" alone not Delaware.
        assert classify_location("Berlin, DE", False) == "international"
        assert classify_location("Remote in general", True) == "ambiguous"

    def test_remote_flag_plus_state_abbreviation(self):
        assert is_us_based("NYC", True) is False  # "NYC" is not the two-letter code
        assert is_us_based("Remote â€” NY", True) is True


class TestDateKind:
    """Posted dates vs last-updated dates stay distinguishable."""

    def test_greenhouse_dates_are_updated_kind(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "title": "Security Engineer",
                    "id": 12345,
                    "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/12345",
                    "location": {"name": "Remote â€” US"},
                    "updated_at": "2026-11-15T10:00:00+00:00",
                    "content": "<p>python</p>",
                }
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = GreenhouseSource(boards=["anthropic"]).fetch()
        assert len(postings) == 1
        assert postings[0].date_kind == "updated"  # never claimed as "posted"

    def test_greenhouse_prefers_first_published(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "title": "Security Engineer",
                    "id": 12345,
                    "absolute_url": "https://boards.greenhouse.io/anthropic/jobs/12345",
                    "location": {"name": "Remote â€” US"},
                    "first_published": "2026-11-14T08:00:00+00:00",
                    "updated_at": "2026-11-15T10:00:00+00:00",
                    "content": "<p>python</p>",
                }
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = GreenhouseSource(boards=["anthropic"]).fetch()
        assert len(postings) == 1
        assert postings[0].date_kind == "posted"  # true publication date wins
        assert postings[0].posted_at is not None
        assert postings[0].posted_at.strftime("%Y-%m-%d") == "2026-11-14"

    def test_arbeitnow_dates_are_posted_kind(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "data": [
                {
                    "slug": "python-engineer-123",
                    "title": "Python Engineer",
                    "company_name": "ACME",
                    "url": "https://www.arbeitnow.com/jobs/python-engineer-123",
                    "location": "New York, NY",
                    "remote": False,
                    "created_at": 1763250000,
                    "description": "<p>python</p>",
                    "tags": ["python"],
                    "job_type": "full_time",
                }
            ]
        }
        # Return rows only for page 1 so the pagination loop terminates.
        monkeypatch.setattr(
            job_sources,
            "_http_get_json",
            lambda url, timeout=15.0, max_retries=None: fixture if "page=1" in url else {"data": []},
        )
        postings = job_sources.ArbeitnowSource().fetch()
        assert len(postings) == 1
        assert postings[0].date_kind == "posted"
        assert postings[0].job_id == "python-engineer-123"
        assert postings[0].employment_type == "full time"

    def test_date_kind_survives_filtering(self):
        posting = _posting(date_kind="updated")
        ranked, _ = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert ranked[0][0].date_kind == "updated"


class TestDuplicates:
    """Stable IDs prevent the same posting from appearing twice."""

    def test_same_url_duplicated(self):
        postings = [_posting(url="https://x.com/1"), _posting(url="https://x.com/1")]
        ranked, stats = filter_and_rank(postings, PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["duplicates"] == 1

    def test_same_job_id_different_url_deduplicated(self):
        a = _posting(job_id="JR-42", url="https://x.com/a")
        b = _posting(job_id="JR-42", url="https://x.com/b?utm_source=tracker")
        ranked, stats = filter_and_rank([a, b], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["duplicates"] == 1

    def test_same_job_id_different_source_not_merged(self):
        a = _posting(job_id="JR-42", source="workday:nvidia")
        b = _posting(job_id="JR-42", source="workday:intel")
        ranked, stats = filter_and_rank([a, b], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 2
        assert stats["duplicates"] == 0

    def test_url_query_string_normalized(self):
        a = _posting(url="https://x.com/1?utm_source=rss&id=9")
        b = _posting(url="https://x.com/1")
        ranked, stats = filter_and_rank([a, b], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["duplicates"] == 1


class TestMatchThreshold:
    def test_below_60_excluded(self):
        weak = _posting(title="Software Engineer", description="knows python", url="https://x.com/weak")  # 0% â€” not a security role
        good = _posting(title="Security Engineer", description="python and fastapi", url="https://x.com/good")  # 100%
        ranked, stats = filter_and_rank([weak, good], PROFILE, now=NOW, min_match_percent=60)
        assert [r[0].title for r in ranked] == ["Security Engineer"]
        assert stats["below_match"] == 1

    def test_60_percent_boundary_included(self):
        posting = _posting(title="Security Engineer", description="python, fastapi, testing")
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=60)
        assert len(ranked) == 1
        assert stats["below_match"] == 0

    def test_ranked_by_match_percent_desc(self):
        top = _posting(title="Security Engineer", description="python fastapi", url="https://x.com/top")
        mid = _posting(title="Security Engineer", description="python", url="https://x.com/mid")
        ranked, _ = filter_and_rank([mid, top], PROFILE, now=NOW, min_match_percent=0)
        assert [r[1] for r in ranked] == [100, 80]


class TestSeniorityExclusions:
    """Management and distinguished tracks excluded; IC roles stay."""

    def test_seniority_tracks_excluded(self):
        dropped = [
            _posting(title="Security Manager", url="https://x.com/1"),
            _posting(title="Senior Manager, Security", url="https://x.com/2"),
            _posting(title="Director of Security Engineering", url="https://x.com/3"),
            _posting(title="Head of Security", url="https://x.com/4"),
            _posting(title="VP, Security Engineering", url="https://x.com/5"),
            _posting(title="Vice President of Engineering", url="https://x.com/6"),
            _posting(title="Staff Security Engineer", url="https://x.com/7"),
            _posting(title="Principal Security Engineer", url="https://x.com/8"),
            _posting(title="Distinguished Engineer", url="https://x.com/9"),
            _posting(title="Chief Information Security Officer", url="https://x.com/10"),
            _posting(title="CISO", url="https://x.com/11"),
        ]
        ranked, stats = filter_and_rank(dropped, PROFILE, now=NOW, min_match_percent=0)
        assert ranked == []
        assert stats["seniority_excluded"] == 11

    def test_senior_engineer_remains_eligible(self):
        posting = _posting(title="Senior Security Engineer")
        ranked, stats = filter_and_rank([posting], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["seniority_excluded"] == 0

    def test_engineer_levels_remain_eligible(self):
        postings = [
            _posting(title="Security Engineer I", url="https://x.com/1"),
            _posting(title="Security Engineer II", url="https://x.com/2"),
            _posting(title="Software Engineer III", url="https://x.com/3"),
        ]
        ranked, stats = filter_and_rank(postings, PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 3
        assert stats["seniority_excluded"] == 0

    def test_word_boundaries_no_false_positives(self):
        # "Management"/"Officer" substrings must not trip the filter;
        # "manager" matches only as a whole word.
        keep = _posting(title="Detection Engineering Specialist", url="https://x.com/ok")
        ranked, stats = filter_and_rank([keep], PROFILE, now=NOW, min_match_percent=0)
        assert len(ranked) == 1
        assert stats["seniority_excluded"] == 0

    def test_custom_exclude_words(self):
        posting = _posting(title="Lead Security Engineer")
        ranked, _ = filter_and_rank(
            [posting], PROFILE, now=NOW, min_match_percent=0,
            exclude_title_words={"lead"},
        )
        assert ranked == []


class TestKeywordExpansion:
    def test_cybersecurity_expands_to_related_terms(self, test_settings):
        from backend.database.session import build_engine, build_session_factory, init_db

        engine = build_engine(test_settings)
        factory = build_session_factory(engine)
        init_db(engine, factory)
        db = factory()
        profile = build_search_profile(db, extra_keywords=["cybersecurity", "burp suite"])
        db.close()
        engine.dispose()
        assert "security" in profile.role_keywords
        assert "infosec" in profile.role_keywords
        assert "burp" in profile.role_keywords

    def test_expanded_keywords_improve_matching(self):
        base = SearchProfile(skill_keywords=["cybersecurity"])
        expanded = SearchProfile(skill_keywords=["cybersecurity", "security", "cyber", "infosec"])
        posting = _posting(title="SOC Analyst", description="monitor security alerts")
        base_pct, base_matched, _ = compute_match(posting, base)
        new_pct, new_matched, _ = compute_match(posting, expanded)
        assert new_pct > base_pct
        assert base_matched == []
        assert "security" in new_matched


class TestBuildSearchProfile:
    def test_uses_newest_candidate(self, test_settings):
        from backend.database.session import build_engine, build_session_factory, init_db

        engine = build_engine(test_settings)
        factory = build_session_factory(engine)
        init_db(engine, factory)
        db = factory()
        db.add(
            Candidate(
                full_name="Test Person",
                current_role="Security Engineer",
                skills="python; fastapi; postgres",
            )
        )
        db.commit()

        profile = build_search_profile(db)
        db.close()
        engine.dispose()

        assert "security" in profile.role_keywords
        assert "engineer" in profile.role_keywords
        assert "python" in profile.skill_keywords

    def test_extra_keywords_merged(self, test_settings):
        from backend.database.session import build_engine, build_session_factory, init_db

        engine = build_engine(test_settings)
        factory = build_session_factory(engine)
        init_db(engine, factory)
        db = factory()
        profile = build_search_profile(db, extra_keywords=["react"])
        db.close()
        engine.dispose()
        assert "react" in profile.role_keywords


class FakeSource:
    name = "fake"

    def __init__(self, postings):
        self.postings = postings

    def fetch(self, limit=100):
        return self.postings[:limit]


class ExplodingSource:
    name = "exploding"

    def fetch(self, limit=100):
        raise RuntimeError("network down")


class TestRunScrape:
    def test_full_pipeline_and_csv(self, tmp_path: Path):
        in_window_match = _posting(title="Security Engineer", description="python fastapi", url="https://x.com/m")
        in_window_miss = _posting(title="Chef", url="https://x.com/c")
        too_old = _posting(title="Security Engineer", url="https://x.com/o", hours_ago=80)
        too_young = _posting(title="Security Engineer", url="https://x.com/y", hours_ago=2)
        result = run_scrape(
            profile=PROFILE,
            min_age_hours=30,  # explicit window: 2h is too young, 30h is in
            max_age_hours=72,
            output_dir=tmp_path,
            sources=[FakeSource([in_window_match, in_window_miss, too_old, too_young])],
            now=NOW,
        )
        assert result.total_fetched == 4
        assert result.too_old == 1
        assert result.too_young == 1
        assert result.below_match == 1  # "Chef" scores 0 < 60
        assert result.matched == 1
        rows = result.csv_path.read_text(encoding="utf-8-sig").strip().splitlines()
        assert len(rows) == 2  # header + the one qualifying posting
        assert "Security Engineer" in rows[1]

    def test_source_failure_does_not_raise(self, tmp_path: Path):
        result = run_scrape(
            profile=PROFILE,
            output_dir=tmp_path,
            sources=[ExplodingSource(), FakeSource([_posting(title="Security Engineer", description="python fastapi")])],
            now=NOW,
        )
        assert result.matched == 1
        assert any("exploding" in e for e in result.errors)
        assert result.per_source["exploding"] == 0
        assert result.csv_path.exists()

    def test_empty_profile_keeps_all_in_window_postings(self, tmp_path: Path):
        postings = [
            _posting(title="Anything", url="https://x.com/1"),
            _posting(title="Whatever", url="https://x.com/2"),
        ]
        result = run_scrape(
            profile=SearchProfile(),
            output_dir=tmp_path,
            sources=[FakeSource(postings)],
            now=NOW,
        )
        assert result.matched == 2

    def test_seen_store_gets_only_exported_listings(self, tmp_path: Path):
        exported = _posting(title="Security Engineer", description="python fastapi", url="https://x.com/exported")
        below_bar = _posting(title="Software Engineer", description="python", url="https://x.com/weak")
        too_young = _posting(title="Security Engineer", description="python fastapi", url="https://x.com/young", hours_ago=2)
        store = SeenStore(tmp_path / "seen_jobs.json")
        result = run_scrape(
            profile=PROFILE,
            min_age_hours=24,  # the 2h-old posting is too young under this window
            max_age_hours=72,
            output_dir=tmp_path,
            sources=[FakeSource([exported, below_bar, too_young])],
            seen_store=store,
            now=NOW,
        )
        assert result.matched == 1
        assert len(store) == 1  # only the exported listing was marked
        assert store.contains_posting(exported)
        assert not store.contains_posting(below_bar)
        assert not store.contains_posting(too_young)


class TestSeenStore:
    def _jp(self, url: str, job_id: str = "") -> JobPosting:
        return _posting(url=url, job_id=job_id)

    def test_identity_prefers_job_id_and_survives_metadata_edits(self, tmp_path: Path):
        """A job whose description changed is still the same job."""
        store = SeenStore(tmp_path / "seen.json")
        original = self._jp(url="https://x.com/1", job_id="123")
        edited = _posting(url="https://x.com/1", job_id="123", description="updated description")
        store.mark([original])
        assert store.contains_posting(edited)

    def test_url_fallback_when_no_job_id(self, tmp_path: Path):
        store = SeenStore(tmp_path / "seen.json")
        store.mark([self._jp(url="https://Example.com/job/1?utm_source=x")])
        assert store.contains_posting(self._jp(url="https://example.com/job/1"))

    def test_roundtrip_and_prune(self, tmp_path: Path):
        # Use the current clock: a fixed NOW becomes stale once the prune
        # window passes, making a fresh entry look old on reload.
        now = datetime.now(timezone.utc)
        store = SeenStore(tmp_path / "seen.json", prune_days=7)
        store.mark([self._jp(url="https://example.com/old")], when=now - timedelta(days=10))
        assert len(store) == 0  # pruned
        store.mark([self._jp(url="https://example.com/new")], when=now)
        reloaded = SeenStore(tmp_path / "seen.json")
        assert reloaded.contains_posting(self._jp(url="https://example.com/new"))


class TestWriteCsv:
    def test_csv_written_even_when_empty(self, tmp_path: Path):
        path = write_csv([], tmp_path, now=NOW)
        assert path.exists()
        header = path.read_text(encoding="utf-8-sig").splitlines()[0]
        assert header.split(",") == CSV_COLUMNS

    def test_csv_schema_and_naming(self, tmp_path: Path):
        posting = _posting(
            title="Security Engineer",
            company="ACME",
            hours_ago=30,
            location="Remote â€” US",
            remote=True,
            job_id="12345",
            employment_type="Full time",
        )
        path = write_csv([(posting, 100, ["python", "fastapi"], "title matches target security role")], tmp_path, now=NOW)
        assert path.name == "jobs_2026-11-16_1roles.csv"

        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
        assert len(rows) == 1
        row = rows[0]
        assert list(row.keys()) == CSV_COLUMNS
        assert row["Date Posted"] == "2026-11-15 06:00 UTC"  # NOW - 30h
        assert row["Match Percentage"] == "100"
        assert row["Job Title"] == "Security Engineer"
        assert row["Company"] == "ACME"
        assert row["Location"] == "Remote â€” US"
        assert row["Remote Status"] == "Remote"
        assert row["Employment Type"] == "Full time"
        assert row["Matched Skills"] == "python;fastapi"
        assert row["Match Explanation"] == "title matches target security role"
        assert row["Job ID"] == "12345"
        assert row["Application URL"] == "https://example.com/job/1"

    def test_same_day_rerun_does_not_overwrite(self, tmp_path: Path):
        posting = _posting()
        first = write_csv([(posting, 90, ["python"], "why")], tmp_path, now=NOW)
        second = write_csv([(posting, 90, ["python"], "why")], tmp_path, now=NOW)
        assert first != second
        assert second.exists() and first.exists()


class TestParseDatetime:
    def test_iso_with_z(self):
        parsed = _parse_datetime("2026-11-16T10:00:00Z")
        assert parsed is not None and parsed.tzinfo is not None

    def test_unix_timestamp(self):
        parsed = _parse_datetime(1763250000)
        assert parsed is not None and parsed.tzinfo is not None

    def test_garbage_returns_none(self):
        assert _parse_datetime("not a date") is None
        assert _parse_datetime(None) is None
        assert _parse_datetime("") is None


class TestProviderJobIds:
    """Providers expose stable IDs and employment types where available."""

    def test_ashby_parses_id_and_employment_type(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "title": "Security Engineer",
                    "id": "abc-uuid",
                    "employmentType": "FULL_TIME",
                    "location": "San Francisco",
                    "secondaryLocations": [],
                    "publishedAt": "2026-11-15T10:00:00.000+00:00",
                    "isListed": True,
                    "isRemote": False,
                    "department": "Security",
                    "jobUrl": "https://jobs.ashbyhq.com/notion/abc-uuid",
                },
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = job_sources.AshbySource(companies=["notion"]).fetch()
        assert postings[0].job_id == "abc-uuid"
        assert postings[0].employment_type == "FULL TIME"

    def test_lever_parses_id_and_commitment(self, monkeypatch):
        from backend.providers import job_sources

        fixture = [
            {
                "id": "lever-abc",
                "text": "Security Engineer",
                "createdAt": 1763250000000,
                "categories": {"location": "New York", "team": "Security", "commitment": "Full-time"},
                "workplaceType": "Remote",
                "descriptionPlain": "<p>python</p>",
                "hostedUrl": "https://jobs.lever.co/spotify/lever-abc",
            }
        ]
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = job_sources.LeverSource(companies=["spotify"]).fetch()
        p = postings[0]
        assert p.job_id == "lever-abc"
        assert p.employment_type == "Full-time"
        assert p.remote is True
        assert p.workplace_type == "Remote"
        assert p.posted_at is not None and p.posted_at.tzinfo is not None

    def test_ashby_hybrid_workplace_type_overrides_remote_flag(self, monkeypatch):
        """OpenAI's board sets isRemote=True on hybrid roles; the
        structured workplaceType must win when deciding remoteness."""
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "title": "Sales Manager, Global Ads Solutions",
                    "id": "abc-hybrid",
                    "location": "San Francisco",
                    "secondaryLocations": [],
                    "publishedAt": "2026-11-15T10:00:00.000+00:00",
                    "isListed": True,
                    "isRemote": True,
                    "workplaceType": "Hybrid",
                    "jobUrl": "https://jobs.ashbyhq.com/openai/abc-hybrid",
                },
                {
                    "title": "Security Engineer",
                    "id": "abc-remote",
                    "location": "San Francisco",
                    "secondaryLocations": [],
                    "publishedAt": "2026-11-15T10:00:00.000+00:00",
                    "isListed": True,
                    "isRemote": True,
                    "workplaceType": "Remote",
                    "jobUrl": "https://jobs.ashbyhq.com/openai/abc-remote",
                },
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = job_sources.AshbySource(companies=["openai"]).fetch()
        hybrid, remote = postings
        assert hybrid.workplace_type == "Hybrid"
        assert remote.workplace_type == "Remote"
        assert _is_remote(hybrid) is False
        assert _is_remote(remote) is True

    def test_ashby_secondary_locations_render_readably(self, monkeypatch):
        """Dict-shaped secondaryLocations become names, not dict dumps."""
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "title": "Security Engineer",
                    "id": "abc-uuid",
                    "location": "San Francisco",
                    "secondaryLocations": [
                        {
                            "location": "New York City",
                            "address": {"postalAddress": {"addressCountry": "United States"}},
                        },
                        "Austin",
                    ],
                    "publishedAt": "2026-11-15T10:00:00.000+00:00",
                    "isListed": True,
                    "isRemote": False,
                    "jobUrl": "https://jobs.ashbyhq.com/openai/abc-uuid",
                },
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = job_sources.AshbySource(companies=["openai"]).fetch()
        assert postings[0].location == "San Francisco; New York City; Austin"

    def test_lever_bad_company_is_graceful(self, monkeypatch):
        from backend.providers import job_sources

        def explode(url, timeout=15.0):
            raise job_sources.HTTPError(url, 404, "not found", None, None)

        monkeypatch.setattr(job_sources, "_http_get_json", explode)
        assert job_sources.LeverSource(companies=["nope"]).fetch() == []

    def test_workday_extracts_jr_id(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobPostings": [
                {
                    "title": "Deep Learning Engineer",
                    "externalPath": "/job/Santa-Clara/Deep-Learning-Engineer_JR-25509",
                    "locationsText": "US, CA, Santa Clara",
                    "postedOn": "Posted Today",
                },
            ]
        }
        monkeypatch.setattr(job_sources, "_http_post_json", lambda url, body, timeout=15.0: fixture)
        postings = job_sources.WorkdaySource(
            sites=["nvidia@nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"]
        ).fetch(limit=20)
        assert postings[0].job_id == "JR-25509"
        assert postings[0].posted_at is not None
        # Canonical public form: no locale segment.  Workday answers
        # /en/{site}/... with HTTP 429 ("job links don't open").
        assert postings[0].url == (
            "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
            "/job/Santa-Clara/Deep-Learning-Engineer_JR-25509"
        )
        assert "/en/" not in postings[0].url

    def test_workday_detail_parts_accepts_both_url_forms(self):
        from backend.providers import job_sources

        old = (
            "https://nvidia.wd5.myworkdayjobs.com/en/NVIDIAExternalCareerSite"
            "/job/Remote/Security-Engineer_JR1"
        )
        new = (
            "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"
            "/job/Remote/Security-Engineer_JR1"
        )
        expected = (
            "nvidia.wd5.myworkdayjobs.com",
            "NVIDIAExternalCareerSite",
            "job/Remote/Security-Engineer_JR1",
        )
        assert job_sources.WorkdaySource.detail_parts(old) == expected
        assert job_sources.WorkdaySource.detail_parts(new) == expected

    def test_workday_applies_us_remote_facets_and_paginates(self, monkeypatch):
        from backend.providers import job_sources

        calls: list[dict] = []

        def row(index: int) -> dict:
            return {
                "title": f"Security Engineer {index}",
                "externalPath": f"/job/Remote/Security-Engineer-{index}_JR{index}",
                "locationsText": "US, CA, Remote",
                "postedOn": "Posted Today",
            }

        facets = [
            {
                "facetParameter": "locationHierarchy1",
                "values": [
                    {
                        "descriptor": "United States of America",
                        "id": "us-id",
                        "count": 300,
                    }
                ],
            },
            {
                "facetParameter": "locationHierarchy2",
                "values": [{"descriptor": "Remote", "id": "remote-id", "count": 35}],
            },
        ]

        def fake(url, body, timeout=15.0):
            calls.append(dict(body))
            if not body.get("appliedFacets"):
                return {"total": 900, "jobPostings": [row(0)], "facets": facets}
            offset = int(body.get("offset") or 0)
            return {
                "total": 35,
                "jobPostings": [row(i) for i in range(offset, min(offset + 20, 35))],
            }

        monkeypatch.setattr(job_sources, "_http_post_json", fake)
        source = job_sources.WorkdaySource(
            sites=["nvidia@nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"],
            max_pages=5,
        )
        postings = source.fetch(limit=100)
        stats = source.stats["workday:nvidia"]

        assert calls[0]["appliedFacets"] == {}
        assert calls[1]["appliedFacets"] == {
            "locationHierarchy1": ["us-id"],
            "locationHierarchy2": ["remote-id"],
        }
        assert postings and len(postings) == 35
        assert all(posting.remote for posting in postings)
        assert all(posting.geo_country == "US" for posting in postings)
        assert stats.total_reported == 35
        assert stats.us_remote_facet is True
        assert stats.raw_rows == 35
        assert stats.pages == 3  # probe + two filtered pages

    def test_workday_keeps_pages_when_a_later_page_fails(self, monkeypatch):
        from backend.providers import job_sources

        def row(index: int) -> dict:
            return {
                "title": f"Security Engineer {index}",
                "externalPath": f"/job/Remote/Security-Engineer-{index}_JR{index}",
                "locationsText": "US, CA, Remote",
                "postedOn": "Posted Today",
            }

        def fake(url, body, timeout=15.0):
            offset = int(body.get("offset") or 0)
            if offset == 0:
                return {"total": 60, "jobPostings": [row(i) for i in range(20)]}
            raise job_sources.HTTPError(url, 429, "too many requests", None, None)

        monkeypatch.setattr(job_sources, "_http_post_json", fake)
        source = job_sources.WorkdaySource(
            sites=["nvidia@nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"],
            max_pages=5,
            use_facets=False,
        )
        postings = source.fetch(limit=100)

        assert len(postings) == 20
        stats = source.stats["workday:nvidia"]
        assert stats.requests_failed == 1
        assert stats.errors

    def test_workday_stops_paging_when_a_page_is_older_than_the_window(self, monkeypatch):
        from backend.providers import job_sources

        calls: list[int] = []

        def row(index: int, label: str) -> dict:
            return {
                "title": f"Security Engineer {index}",
                "externalPath": f"/job/Remote/Security-Engineer-{index}_JR{index}",
                "locationsText": "US, CA, Remote",
                "postedOn": label,
            }

        def fake(url, body, timeout=15.0):
            offset = int(body.get("offset") or 0)
            calls.append(offset)
            if offset == 0:
                return {
                    "total": 1000,
                    "jobPostings": [row(i, "Posted Today") for i in range(20)],
                }
            return {
                "total": 1000,
                "jobPostings": [row(20 + i, "Posted 30+ Days Ago") for i in range(20)],
            }

        monkeypatch.setattr(job_sources, "_http_post_json", fake)
        source = job_sources.WorkdaySource(
            sites=["intel@intel.wd1.myworkdayjobs.com/External"],
            max_pages=10,
            use_facets=False,
            max_age_hours=72.0,
            stop_when_stale=True,
        )
        postings = source.fetch(limit=1000)
        stats = source.stats["workday:intel"]

        assert [call for call in calls] == [0, 20]
        assert len(postings) == 40
        assert stats.stopped_on_age is True
        assert stats.pages == 2

    def test_workday_does_not_stop_on_a_mixed_page(self, monkeypatch):
        from backend.providers import job_sources

        calls: list[int] = []

        def row(index: int, label: str) -> dict:
            return {
                "title": f"Security Engineer {index}",
                "externalPath": f"/job/Remote/Security-Engineer-{index}_JR{index}",
                "locationsText": "US, CA, Remote",
                "postedOn": label,
            }

        def fake(url, body, timeout=15.0):
            offset = int(body.get("offset") or 0)
            calls.append(offset)
            if offset == 0:
                return {
                    "total": 40,
                    "jobPostings": [row(i, "Posted 30+ Days Ago") for i in range(20)],
                }
            return {
                "total": 40,
                "jobPostings": [row(20 + i, "Posted Today") for i in range(20)],
            }

        monkeypatch.setattr(job_sources, "_http_post_json", fake)
        source = job_sources.WorkdaySource(
            sites=["intel@intel.wd1.myworkdayjobs.com/External"],
            max_pages=10,
            use_facets=False,
            max_age_hours=72.0,
        )
        postings = source.fetch(limit=1000)
        stats = source.stats["workday:intel"]

        assert calls == [0, 20]
        assert len(postings) == 40
        assert stats.stopped_on_age is False

    def test_workday_time_budget_returns_partial_pages(self, monkeypatch):
        from backend.providers import job_sources

        def row(index: int) -> dict:
            return {
                "title": f"Security Engineer {index}",
                "externalPath": f"/job/Remote/Security-Engineer-{index}_JR{index}",
                "locationsText": "US, CA, Remote",
                "postedOn": "Posted Today",
            }

        def fake(url, body, timeout=15.0):
            offset = int(body.get("offset") or 0)
            return {
                "total": 1000,
                "jobPostings": [row(offset + i) for i in range(20)],
            }

        monkeypatch.setattr(job_sources, "_http_post_json", fake)
        source = job_sources.WorkdaySource(
            sites=["intel@intel.wd1.myworkdayjobs.com/External"],
            max_pages=10,
            use_facets=False,
            time_budget_seconds=0.0,
        )
        postings = source.fetch(limit=1000)
        stats = source.stats["workday:intel"]

        assert len(postings) == 20
        assert stats.pages == 1
        assert stats.budget_exhausted is True
        assert "time budget" in stats.errors[-1]

    def test_workday_detail_normalizes_locations_dates_and_description(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobPostingInfo": {
                "location": "US, CA, Remote",
                "additionalLocations": [{"descriptor": "US, TX, Austin"}],
                "country": {"descriptor": "United States of America"},
                "startDate": "2026-11-16",
                "timeType": "Full time",
                "remoteType": "Remote",
                "jobDescription": "<p>Build <b>security</b> tooling.</p>",
                "title": "Security Engineer",
            }
        }
        monkeypatch.setattr(
            job_sources,
            "_http_get_json",
            lambda url, timeout=15.0, max_retries=None: fixture,
        )
        source = job_sources.WorkdaySource(
            sites=["nvidia@nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite"]
        )
        posting = job_sources.JobPosting(
            source="workday:nvidia",
            title="Security Engineer",
            company="nvidia",
            url=(
                "https://nvidia.wd5.myworkdayjobs.com/en/NVIDIAExternalCareerSite"
                "/job/Remote/Security-Engineer_JR1"
            ),
        )
        detail = source.fetch_detail(posting)
        assert detail is not None
        assert detail["locations"] == ["US, CA, Remote", "US, TX, Austin"]
        assert detail["start_date"].strftime("%Y-%m-%d") == "2026-11-16"

        job_sources.WorkdaySource.apply_detail(posting, detail)
        assert posting.location.startswith("US, CA, Remote | US, TX, Austin")
        assert "security" in posting.description
        assert "<b>" not in posting.description
        assert posting.employment_type == "Full time"
        assert posting.posted_at.strftime("%Y-%m-%d") == "2026-11-16"
        assert "explicit" in posting.date_precision

    def test_greenhouse_bad_board_is_graceful(self, monkeypatch):
        from backend.providers import job_sources

        def explode(url, timeout=15.0):
            raise job_sources.URLError("board down")

        monkeypatch.setattr(job_sources, "_http_get_json", explode)
        assert GreenhouseSource(boards=["nonexistent-board-xyz"]).fetch() == []

    def test_greenhouse_one_throttled_board_does_not_stop_the_rest(self, monkeypatch):
        from backend.providers import job_sources

        calls: list[str] = []

        def fixture(name: str) -> dict:
            return {
                "jobs": [
                    {
                        "title": f"Security Engineer {name}",
                        "id": name,
                        "absolute_url": f"https://boards.greenhouse.io/{name}/jobs/1",
                        "location": {"name": "Remote - US"},
                        "first_published": "2026-11-15T10:00:00+00:00",
                    }
                ]
            }

        def fake(url, timeout=15.0, max_retries=None):
            calls.append(url)
            if "throttled" in url:
                raise job_sources.HTTPError(url, 429, "too many requests", None, None)
            name = url.split("/boards/")[1].split("/")[0]
            return fixture(name)

        monkeypatch.setattr(job_sources, "_http_get_json", fake)
        source = GreenhouseSource(boards=["throttled", "acme", "globex"])
        postings = source.fetch()

        assert [p.company for p in postings] == ["Acme", "Globex"]
        assert source.targets_failed == ["throttled"]
        assert source.targets_ok == ["acme", "globex"]
        # Fail-fast: the throttled board is tried exactly once, not retried
        # with the transport's 15-60s backoff.
        assert sum("throttled" in url for url in calls) == 1

    def test_greenhouse_stops_scanning_after_consecutive_throttles(self, monkeypatch):
        from backend.providers import job_sources

        calls: list[str] = []

        def fake(url, timeout=15.0, max_retries=None):
            calls.append(url)
            raise job_sources.HTTPError(url, 429, "too many requests", None, None)

        monkeypatch.setattr(job_sources, "_http_get_json", fake)
        source = GreenhouseSource(boards=["a", "b", "c", "d", "e"])
        assert source.fetch() == []
        assert len(calls) == job_sources.RATE_LIMIT_TRIP_AFTER
        assert source.targets_failed == ["a", "b", "c"]
        assert source.targets_skipped == ["d", "e"]

    def test_greenhouse_extracts_job_id(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "title": "Security Engineer",
                    "id": 987654,
                    "absolute_url": "https://boards.greenhouse.io/acme/jobs/987654",
                    "location": {"name": "New York, NY"},
                    "updated_at": "2026-11-15T10:00:00+00:00",
                    "content": "<p>python</p>",
                }
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = GreenhouseSource(boards=["acme"]).fetch()
        assert postings[0].job_id == "987654"

    def test_jobicy_parses_id_and_employment_type(self, monkeypatch):
        from backend.providers import job_sources

        fixture = {
            "jobs": [
                {
                    "id": 162704,
                    "jobTitle": "Security Operations Engineer",
                    "companyName": "Samsara",
                    "url": "https://jobicy.com/jobs/162704-x",
                    "jobGeo": "USA",
                    "remote": True,
                    "pubDate": "2026-11-15T10:00:00-00:00",
                    "jobExcerpt": "<p>security</p>",
                    "jobLevel": "Senior",
                    "employmentType": "full-time",
                }
            ]
        }
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = job_sources.JobicySource().fetch()
        assert postings[0].job_id == "162704"
        assert postings[0].employment_type == "full time"
        assert postings[0].remote is True

    def test_remoteok_parses_id(self, monkeypatch):
        from backend.providers import job_sources

        fixture = [
            {"slug": "legal", "description": "legal notice"},  # first element skipped
            {
                "id": "abc123",
                "position": "Application Security Engineer",
                "company": "Dropbox",
                "url": "https://remoteok.com/remote-jobs/abc123",
                "location": "",
                "date": "2026-11-15T10:00:00Z",
                "description": "<p>security</p>",
                "tags": ["security"],
                "salary_min": 120000,
                "salary_max": 180000,
            },
        ]
        monkeypatch.setattr(job_sources, "_http_get_json", lambda url, timeout=15.0, max_retries=None: fixture)
        postings = job_sources.RemoteOKSource().fetch()
        assert len(postings) == 1
        assert postings[0].job_id == "abc123"
        assert postings[0].salary_min == 120000


class TestScrapeEndpoint:
    def test_post_scrape_returns_summary(self, client, monkeypatch):
        from backend.api.v1 import jobs as jobs_api

        class FakeResult:
            csv_path = Path("C:/fake/exports/jobs_x.csv")
            total_fetched = 10
            matched = 2
            skipped_no_date = 1
            too_young = 0
            too_old = 3
            duplicates = 0
            already_seen = 1
            not_remote = 0
            not_us = 2
            seniority_excluded = 1
            below_match = 0
            per_source = {"fake": 10}
            errors: list[str] = []
            ran_at = NOW

        captured = {}

        def fake_run_scrape(**kwargs):
            captured.update(kwargs)
            return FakeResult()

        monkeypatch.setattr(jobs_api, "run_scrape", fake_run_scrape)
        response = client.post(
            "/api/v1/jobs/scrape",
            json={"min_age_hours": 24, "max_age_hours": 72, "min_match_percent": 60},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["total_fetched"] == 10
        assert body["matched"] == 2
        assert body["too_old"] == 3
        assert body["not_us"] == 2
        assert body["seniority_excluded"] == 1
        assert body["below_match"] == 0
        assert "csv_path" in body
        assert captured["min_age_hours"] == 24
        assert captured["max_age_hours"] == 72
        assert captured["min_match_percent"] == 60

    def test_scrape_uses_app_database_not_global_settings(self, client, monkeypatch):
        """Regression: the route must use the app's injected DB and settings.

        Previously it opened its own engine from the cached global settings, which
        pointed at the real ``data/job_app.db`` and failed with "no such table:
        candidates" because ``init_db`` never ran against that file.
        """
        from backend.api.v1 import jobs as jobs_api
        from backend.config import settings as settings_module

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
            per_source = {"fake": 1}
            errors: list[str] = []
            ran_at = NOW

        def forbidden_global_settings():
            raise AssertionError("route must not read the cached global settings")

        monkeypatch.setattr(settings_module, "get_settings", forbidden_global_settings)
        monkeypatch.setattr(jobs_api, "run_scrape", lambda **kwargs: FakeResult())
        response = client.post("/api/v1/jobs/scrape", json={})
        assert response.status_code == 200
        assert response.json()["matched"] == 1

    def test_post_scrape_validates_negative_age(self, client, monkeypatch):
        response = client.post("/api/v1/jobs/scrape", json={"min_age_hours": -1})
        assert response.status_code == 422

    def test_list_exports(self, client, test_settings):
        exports_dir = test_settings.resolved_data_dir / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)
        (exports_dir / "jobs_2026-11-16_3roles.csv").write_text("title\n", encoding="utf-8")
        response = client.get("/api/v1/jobs/exports")
        assert response.status_code == 200
        body = response.json()
        assert body["files"][0]["name"] == "jobs_2026-11-16_3roles.csv"


def test_fail_fast_429_does_not_sleep_before_raising(monkeypatch):
    """A one-attempt request must not sit in a 15-60s backoff."""
    from backend.providers import job_sources

    sleeps: list[float] = []
    monkeypatch.setattr(job_sources, "REQUEST_DELAY_RANGE", (0.0, 0.0))
    monkeypatch.setattr(job_sources.time, "sleep", lambda seconds: sleeps.append(seconds))

    def explode(request, timeout=15.0):
        raise job_sources.HTTPError(request.full_url, 429, "too many requests", None, None)

    monkeypatch.setattr(job_sources, "urlopen", explode)
    with pytest.raises(job_sources.HTTPError):
        job_sources._http_get_json("https://example.test/jobs", max_retries=1)
    assert sleeps == []
