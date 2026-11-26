"""United States geographic eligibility classifier.

Decides whether a posting is US-based based on the posting's own text:
its location, remote flag, and title. A US company's careers page does
NOT make a job a US job — the posting's location data decides.

Classification logic (strict, per project policy):
1. Explicit US markers (state names/abbrevs, "US", "United States",
   "Washington, DC", remote-US phrases) -> US. This includes postings
   listing the US among other options ("Remote - US or Canada"): US
   eligibility is explicitly established there.
2. Otherwise, a recognized non-US country/region marker -> not US.
3. Otherwise, a worldwide/global/anywhere remote posting -> ambiguous,
   not included (US eligibility is not established).
4. Anything else (empty, city-only, bare "Hybrid") -> ambiguous, not
   included.

We would rather miss a job than export an international one.
"""

from __future__ import annotations

import re

# Markers that explicitly establish US eligibility. "us" is matched on
# word boundaries so "Rust"/"Australia" never match.
_US_MARKERS = (
    "united states",
    "united states of america",
    "usa",
    "u.s.a",
    "u.s",
    "us",  # word-boundary matched (e.g. "US, CA, Santa Clara")
    "washington, dc",
    "washington dc",
    "remote - us",
    "remote (us)",
    "remote us",
    "us remote",
    "us-only",
    "us only",
    "us based",
    "us-based",
)

# US states: names and two-letter abbreviations (the latter matched on
# word boundaries only, so "in" the state code never matches the word
# "in").
_US_STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct",
    "delaware": "de", "florida": "fl", "georgia": "ga", "hawaii": "hi",
    "idaho": "id", "illinois": "il", "indiana": "in", "iowa": "ia",
    "kansas": "ks", "kentucky": "ky", "louisiana": "la", "maine": "me",
    "maryland": "md", "massachusetts": "ma", "michigan": "mi",
    "minnesota": "mn", "mississippi": "ms", "missouri": "mo",
    "montana": "mt", "nebraska": "ne", "nevada": "nv",
    "new hampshire": "nh", "new jersey": "nj", "new mexico": "nm",
    "new york": "ny", "north carolina": "nc", "north dakota": "nd",
    "ohio": "oh", "oklahoma": "ok", "oregon": "or",
    "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx",
    "utah": "ut", "vermont": "vt", "virginia": "va",
    "washington state": "wa",  # plain "washington" is ambiguous with DC/the word
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
}

# Two-letter codes never matched as bare tokens (too ambiguous):
_AMBIGUOUS_STATE_CODES = {"in", "or", "me", "de", "hi", "la", "ok"}

# Recognized non-US countries/regions. If any appears, the posting is
# international (or at minimum not verifiably US).
_NON_US_MARKERS = (
    "canada", "toronto", "vancouver", "montreal", "ottawa",
    "uk", "united kingdom", "england", "scotland", "wales", "london",
    "ireland", "dublin",
    "germany", "deutschland", "berlin", "munich", "hamburg",
    "france", "paris", "netherlands", "amsterdam", "belgium",
    "spain", "madrid", "portugal", "lisbon", "italy", "milan", "rome",
    "poland", "warsaw", "krakow", "romania", "bucharest", "hungary",
    "bulgaria", "sofia", "czech", "prague", "austria", "vienna",
    "switzerland", "zurich", "geneva", "sweden", "stockholm",
    "norway", "oslo", "denmark", "copenhagen", "finland", "helsinki",
    "ukraine", "kyiv", "greece", "athens", "estonia", "latvia",
    "lithuania", "serbia", "slovakia", "slovenia", "croatia",
    "europe", "emea", "eu",
    "india", "bangalore", "bengaluru", "mumbai", "delhi", "hyderabad",
    "pune", "chennai", "gurgaon", "noida",
    "singapore", "japan", "tokyo", "osaka", "south korea", "seoul",
    "china", "beijing", "shanghai", "shenzhen", "hong kong", "taiwan",
    "taipei", "australia", "sydney", "melbourne", "brisbane", "perth",
    "new zealand", "auckland", "apac",
    "brazil", "sao paulo", "argentina", "buenos aires", "chile",
    "colombia", "bogota", "mexico", "mexico city", "guadalajara",
    "costa rica", "guatemala", "panama", "peru", "lima", "uruguay",
    "latam", "latin america", "south america", "central america",
    "dubai", "uae", "israel", "tel aviv", "saudi arabia", "qatar",
    "south africa", "nigeria", "lagos", "kenya", "egypt", "cairo",
    "philippines", "manila", "vietnam", "ho chi minh", "thailand",
    "bangkok", "indonesia", "jakarta", "malaysia", "kuala lumpur",
    "pakistan", "karachi", "lahore", "bangladesh", "nepal", "sri lanka",
)

# Remote posting with no region at all: could be anywhere.
_AMBIGUOUS_REMOTE_MARKERS = (
    "worldwide",
    "global",
    "anywhere",
    "fully distributed",
    "work from anywhere",
)

# Company region codes that structurally exclude the US. Boundary-matched
# (not substring) so "neur" never matches inside "entrepreneur". AMER /
# "Americas" deliberately absent: those regions include the US, so they
# stay ambiguous pending description evidence.
_NON_US_REGION_CODES = (
    "emea",
    "apac",
    "japac",
    "latam",
    "mena",
    "anz",
    "uki",
    "neur",
    "seur",
)


def _contains(text: str, needle: str) -> bool:
    """Word-boundary-ish containment. Two-letter codes need boundaries."""
    if len(needle) <= 2:
        return re.search(rf"(?<![a-z]){re.escape(needle)}(?![a-z])", text) is not None
    return needle in text


def classify_location(location: str, remote: bool, title: str = "") -> str:
    """Classify a posting's geography.

    Returns ``"us"``, ``"international"``, or ``"ambiguous"``.
    """
    text = f"{location} {title}".lower().strip()
    if remote or "remote" in text:
        # Remote posting: US eligibility must be explicit.
        for marker in _US_MARKERS:
            if _contains(text, marker):
                return "us"
        for state_code in _US_STATES.values():
            if state_code in _AMBIGUOUS_STATE_CODES:
                continue
            if re.search(rf"\b{state_code}\b", text):
                return "us"
        for state_name in _US_STATES:
            if _contains(text, state_name):
                return "us"
        for marker in _NON_US_MARKERS:
            if _contains(text, marker):
                return "international"
        for code in _NON_US_REGION_CODES:
            if re.search(rf"\b{code}\b", text):
                return "international"
        for marker in _AMBIGUOUS_REMOTE_MARKERS:
            if _contains(text, marker):
                return "ambiguous"  # worldwide: US not established
        return "ambiguous"  # bare "remote" with no region

    # Non-remote: look for explicit US location data.
    for marker in _US_MARKERS:
        if _contains(text, marker):
            return "us"
    for state_code in _US_STATES.values():
        if state_code in _AMBIGUOUS_STATE_CODES:
            continue
        if re.search(rf"\b{state_code}\b", text):
            return "us"
    for state_name in _US_STATES:
        if _contains(text, state_name):
            return "us"
    for marker in _NON_US_MARKERS:
        if _contains(text, marker):
            return "international"
    for code in _NON_US_REGION_CODES:
        if re.search(rf"\b{code}\b", text):
            return "international"
    # No verifiable geography (city-only, "Hybrid", empty): ambiguous.
    return "ambiguous"


def is_us_based(location: str, remote: bool, title: str = "") -> bool:
    """True only when US eligibility is established by the posting text."""
    return classify_location(location, remote, title) == "us"
