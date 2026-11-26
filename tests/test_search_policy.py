"""Shared age, seniority, and strict-US policy tests.

These are the rules the scraper and the dashboard must agree on.
"""

from __future__ import annotations

import pytest

from backend.services import search_policy as policy


class TestAgePolicy:
    def test_standard_window_boundaries(self):
        # 30h and 71h are fresh; 72h is still inside the standard window.
        assert policy.age_bucket("greenhouse:okta", "Okta", 30) == "fresh"
        assert policy.age_bucket("greenhouse:okta", "Okta", 71) == "fresh"
        assert policy.age_bucket("greenhouse:okta", "Okta", 72) == "fresh"
        assert policy.age_bucket("greenhouse:okta", "Okta", 73) == "archived"

    def test_nvidia_extended_lookback(self):
        assert policy.max_age_hours_for("workday:nvidia", "nvidia") == 336.0
        assert policy.age_bucket("workday:nvidia", "nvidia", 73) == "extended"
        assert policy.age_bucket("workday:nvidia", "nvidia", 200) == "extended"
        assert policy.age_bucket("workday:nvidia", "nvidia", 336) == "extended"
        assert policy.age_bucket("workday:nvidia", "nvidia", 337) == "archived"
        assert policy.is_extended_lookback("workday:nvidia", "nvidia", 200)
        assert not policy.is_extended_lookback("workday:nvidia", "nvidia", 50)
        assert not policy.is_extended_lookback("workday:nvidia", "nvidia", 400)

    def test_explicit_overrides_disable_the_default(self):
        # An explicit mapping is authoritative; {} means "72h only".
        assert policy.max_age_hours_for("workday:nvidia", "nvidia", {}) == 72.0
        assert policy.age_bucket("workday:nvidia", "nvidia", 200, {}) == "archived"
        assert (
            policy.max_age_hours_for("workday:nvidia", "nvidia", {"nvidia": 336})
            == 336.0
        )

    def test_unknown_age_is_not_fresh(self):
        assert policy.age_bucket("greenhouse:okta", "Okta", None) == "unknown"


class TestSeniorityFilter:
    @pytest.mark.parametrize(
        "title",
        [
            "Engineering Manager",
            "Senior Manager, Security",
            "Director of Security",
            "VP, Engineering",
            "Vice President of Platform",
            "Head of Security",
            "Chief Security Officer",
            "Staff Security Engineer",
            "Principal Security Engineer",
            "Distinguished Engineer",
            "Customer Success Manager",
            "Security Supervisor",
            "President",
        ],
    )
    def test_management_titles_are_excluded(self, title):
        assert policy.is_excluded_title(title)

    @pytest.mark.parametrize(
        "title",
        [
            "Security Engineer",
            "Senior Security Engineer",
            "Security Engineer II",
            "Software Engineer, Security",
            "Detection & Response Engineer",
            "Managerial Support Engineer",
            "Staffing Coordinator",
        ],
    )
    def test_ic_titles_are_kept(self, title):
        assert not policy.is_excluded_title(title)


class TestStrictUsGeography:
    @pytest.mark.parametrize(
        "location",
        [
            "Remote - USA",
            "Remote, United States",
            "US, CA, Remote",
            "San Francisco",
            "New York City",
            "Austin, TX",
            "Seattle, WA",
            "Washington, DC",
        ],
    )
    def test_us_locations_pass(self, location):
        assert policy.is_strict_us_location(location)

    @pytest.mark.parametrize(
        "location",
        [
            "London, UK",
            "Vietnam, Remote",
            "India, Bengaluru",
            "Toronto, Canada",
            "Remote (US or Canada)",
            "Remote - EMEA",
            "Sydney, Australia",
            "Remote",
            "",
        ],
    )
    def test_non_us_and_ambiguous_locations_fail(self, location):
        assert not policy.is_strict_us_location(location)

    def test_description_can_resolve_an_ambiguous_location(self):
        verdict, reason = policy.strict_us_verdict(
            "Remote",
            "Candidates must be located in the United States.",
        )
        assert verdict == "us"
        assert "description" in reason

    def test_non_us_marker_wins_over_us_marker(self):
        verdict, _ = policy.strict_us_verdict("US or Canada - Remote", "")
        assert verdict == "not_us"

    @pytest.mark.parametrize(
        "location",
        [
            "Tbilisi",
            "Toronto, CA",
            "Remote - CA",
            "Dublin, CA",
            "London, KY",
            "Panama City, FL",
            "Perth Amboy, NJ",
        ],
    )
    def test_ambiguous_and_city_cases(self, location):
        verdict, reason = policy.strict_us_verdict(location, "")
        # Tbilisi has no US qualifier and is not an ambiguous city, so it
        # stays unverified (default deny) rather than becoming an error.
        if location == "Tbilisi":
            assert verdict == "unverified"
        elif location == "Toronto, CA":
            # "CA" here is Canada beside an explicit non-US city.
            assert verdict == "not_us"
        else:
            assert verdict == "us", reason

    def test_lowercase_state_code_is_not_a_us_qualifier(self):
        verdict, _ = policy.strict_us_verdict("Dublin, ca", "")
        assert verdict != "us"

    @pytest.mark.parametrize(
        "location",
        ["Paris, France", "London, UK", "Dublin, Ireland", "Remote - EMEA"],
    )
    def test_explicit_non_us_still_wins_for_ambiguous_cities(self, location):
        assert not policy.is_strict_us_location(location)


class TestSeniorityTerms:
    @pytest.mark.parametrize(
        "title",
        [
            "Dir. of Security",
            "Security Mgr",
            "SVP, Security",
            "EVP Engineering",
            "AVP, Security Operations",
            "Head, Security Engineering",
        ],
    )
    def test_new_management_forms_are_excluded(self, title):
        assert policy.is_excluded_title(title)

    @pytest.mark.parametrize(
        "title",
        ["Team Lead, Detection", "Security Fellow", "Lead Security Engineer"],
    )
    def test_lead_and_fellow_are_kept_by_default(self, title):
        assert not policy.is_excluded_title(title)

    def test_lead_and_fellow_are_opt_in(self):
        assert policy.is_excluded_title("Team Lead, Detection", exclude_lead=True)
        assert policy.is_excluded_title("Security Fellow", exclude_fellow=True)


class TestRelevanceVerdict:
    @pytest.mark.parametrize(
        "title",
        [
            "Security Engineer",
            "Cloud Security Architect",
            "Detection & Response Engineer",
            "Application Security Analyst",
            "DevSecOps Engineer",
            "Red Team Operator",
        ],
    )
    def test_strong_titles(self, title):
        assert policy.relevance_verdict(title)[0] == "strong"

    @pytest.mark.parametrize(
        "title",
        [
            "Account Executive, Security",
            "Recruiter, Security Engineering",
            "Security Sales Engineer",
            "Physical Security Guard",
            "Marketing Manager, Cyber",
        ],
    )
    def test_negative_titles_win_over_strong_terms(self, title):
        assert policy.relevance_verdict(title)[0] == "irrelevant"

    def test_security_department_promotes_a_plain_title(self):
        verdict, reason = policy.relevance_verdict(
            "Software Engineer", "Security Engineering"
        )
        assert verdict == "strong"
        assert reason == "security department"

    def test_strong_title_beats_a_security_department(self):
        # A strong title is strong whether or not the department agrees.
        assert policy.relevance_verdict("Detection & Response Engineer", "IT")[0] == "strong"

    def test_negative_title_is_not_rescued_by_the_department(self):
        assert policy.relevance_verdict("Account Executive", "Security")[0] == "irrelevant"

    def test_weak_title_is_weak(self):
        assert policy.relevance_verdict("Security Program Coordinator")[0] == "weak"

    def test_unrelated_title_is_irrelevant(self):
        assert policy.relevance_verdict("Backend Engineer", "Platform")[0] == "irrelevant"
        assert policy.relevance_verdict("")[0] == "irrelevant"
