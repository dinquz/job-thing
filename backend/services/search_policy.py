"""Shared search policy used by the scraper and the local dashboard.

This module is deliberately standard-library only.  The dashboard is a
standalone stdlib server, so it can import this module without pulling in
FastAPI/pydantic, while the scraper uses exactly the same rules.

What lives here:

* Publication-age limits, including NVIDIA's extended 14-day lookback.
* Age buckets (``fresh`` / ``extended`` / ``archived`` / ``unknown``).
* The management / over-seniority title exclusions.
* Strict US geography classification for the display layer.

Keeping these rules in one place stops the scraper and the dashboard from
disagreeing about what "fresh", "US", or "manager" means.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Publication age
# ---------------------------------------------------------------------------

DEFAULT_MAX_AGE_HOURS = 72.0
NVIDIA_MAX_AGE_HOURS = 336.0  # 14 days
FRESH_WINDOW_HOURS = 72.0

# Sources that get an extended lookback instead of the standard 72h window.
EXTENDED_LOOKBACK_TENANTS = frozenset({"nvidia"})


def platform_of(source: str) -> str:
    """``workday:nvidia`` -> ``workday``; ``greenhouse:okta`` -> ``greenhouse``."""
    return (source or "").split(":", 1)[0].strip().lower()


def tenant_of(source: str, company: str = "") -> str:
    """Return the employer identifier for a source, lower-cased.

    Workday rows carry the tenant in ``source`` (``workday:nvidia``); other
    providers carry the board/company in ``company``.
    """
    if ":" in (source or ""):
        value = source.split(":", 1)[1]
    else:
        value = company or ""
    return value.strip().lower()


def is_nvidia(source: str, company: str = "") -> bool:
    """True for NVIDIA rows from any provider."""
    tenant = tenant_of(source, company)
    if tenant in EXTENDED_LOOKBACK_TENANTS:
        return True
    return bool(re.search(r"\bnvidia\b", f"{company} {source}", re.IGNORECASE))


def max_age_hours_for(
    source: str,
    company: str = "",
    overrides: dict[str, float] | None = None,
) -> float:
    """Maximum publication age allowed for a source/employer.

    ``overrides`` maps a tenant name (``nvidia``) to a limit, matching the
    shared scraper settings.  Anything unset falls back to the 72h default.
    """
    tenant = tenant_of(source, company)
    if overrides is not None:
        for key, value in overrides.items():
            if key.strip().lower() == tenant or key.strip().lower() == platform_of(source):
                return float(value)
        # An explicit mapping (even an empty one) means "use these overrides
        # and nothing else"; this is how --no-extended-lookback disables the
        # built-in NVIDIA default.
        return DEFAULT_MAX_AGE_HOURS
    if is_nvidia(source, company):
        return NVIDIA_MAX_AGE_HOURS
    return DEFAULT_MAX_AGE_HOURS


def is_extended_lookback(
    source: str,
    company: str,
    age_hours: float | None,
    overrides: dict[str, float] | None = None,
) -> bool:
    """True when a row is only admissible because of an extended limit."""
    if age_hours is None:
        return False
    return (
        FRESH_WINDOW_HOURS < age_hours <= max_age_hours_for(source, company, overrides)
        and max_age_hours_for(source, company, overrides) > FRESH_WINDOW_HOURS
    )


def age_bucket(
    source: str,
    company: str,
    age_hours: float | None,
    overrides: dict[str, float] | None = None,
) -> str:
    """Classify a posting's age for the dashboard.

    ``fresh``    <= 72h
    ``extended`` > 72h but inside a source's longer limit (NVIDIA)
    ``archived`` outside the source limit
    ``unknown``  no verifiable publication date
    """
    if age_hours is None:
        return "unknown"
    if age_hours <= FRESH_WINDOW_HOURS:
        return "fresh"
    if age_hours <= max_age_hours_for(source, company, overrides):
        return "extended"
    return "archived"


# ---------------------------------------------------------------------------
# Title exclusions
# ---------------------------------------------------------------------------

# Management and over-seniority tracks.  Matched on word boundaries so
# "management" does not hit "manager" and "staffing" does not hit "staff".
EXCLUDED_TITLE_TERMS: tuple[str, ...] = (
    "manager",
    "director",
    "head of",
    "vice president",
    "vp",
    "chief",
    "cto",
    "ceo",
    "ciso",
    "coo",
    "cfo",
    "president",
    "supervisor",
    "staff",
    "principal",
    "distinguished",
    # Abbreviations and comma forms.  ``dir`` also matches "Dir." because the
    # period is a word boundary; ``mgr`` matches "Mgr,".
    "dir",
    "mgr",
)

_EXCLUDED_TITLE_RE = re.compile(
    "|".join(rf"\b{re.escape(term)}\b" for term in EXCLUDED_TITLE_TERMS),
    re.IGNORECASE,
)

# "Head, Security Engineering" (comma) in addition to the existing
# "head of" phrase.  A bare ``\bhead\b`` would also work but is broader than
# the requested change, so the comma form is matched explicitly.
_HEAD_COMMA_RE = re.compile(r"\bhead\s*,", re.IGNORECASE)

# SVP / EVP / AVP.  ``\bvp\b`` alone does not match these because "svp" is a
# single token.
_SENIOR_VP_RE = re.compile(r"\b(?:s|e|a)vp\b", re.IGNORECASE)

# Optional flags (off by default) so "Lead" and "Fellow" stay opt-in: both
# appear in legitimate senior-IC security titles.
_LEAD_RE = re.compile(r"\blead\b", re.IGNORECASE)
_FELLOW_RE = re.compile(r"\bfellow\b", re.IGNORECASE)


def is_excluded_title(
    title: str,
    *,
    exclude_lead: bool = False,
    exclude_fellow: bool = False,
) -> bool:
    """True when a title contains a management/over-seniority term."""
    text = title or ""
    if (
        _EXCLUDED_TITLE_RE.search(text)
        or _HEAD_COMMA_RE.search(text)
        or _SENIOR_VP_RE.search(text)
    ):
        return True
    if exclude_lead and _LEAD_RE.search(text):
        return True
    if exclude_fellow and _FELLOW_RE.search(text):
        return True
    return False


def excluded_title_terms() -> tuple[str, ...]:
    return EXCLUDED_TITLE_TERMS


# ---------------------------------------------------------------------------
# Strict US geography
# ---------------------------------------------------------------------------

# Explicit US signals.  "us" is boundary-checked so "Australia" and "Rust"
# never match.
US_MARKERS_RE = re.compile(
    r"\busa\b"
    r"|\bu\.s\.a\.?\b"
    r"|(?<![a-z])u\.?s\.?(?![a-z])"
    r"|\bunited states(?: of america)?\b"
    r"|\bwashington,?\s*d\.?c\.?\b"
    r"|\bremote[ -]?(?:in[ -])?(?:the[ -])?us\b"
    r"|\bus[ -]?remote\b"
    r"|\bus[ -]?only\b"
    r"|\bus[ -]?based\b",
    re.IGNORECASE,
)

US_STATES_RE = re.compile(
    r"\balabama\b|\balaska\b|\barizona\b|\barkansas\b|\bcalifornia\b|\bcolorado\b|"
    r"\bconnecticut\b|\bdelaware\b|\bflorida\b|\bgeorgia\b|\bhawaii\b|\bidaho\b|"
    r"\billinois\b|\bindiana\b|\biowa\b|\bkansas\b|\bkentucky\b|\blouisiana\b|"
    r"\bmaine\b|\bmaryland\b|\bmassachusetts\b|\bmichigan\b|\bminnesota\b|"
    r"\bmississippi\b|\bmissouri\b|\bmontana\b|\bnebraska\b|\bnevada\b|"
    r"\bnew hampshire\b|\bnew jersey\b|\bnew mexico\b|\bnew york\b|"
    r"\bnorth carolina\b|\bnorth dakota\b|\bohio\b|\boklahoma\b|\boregon\b|"
    r"\bpennsylvania\b|\brhode island\b|\bsouth carolina\b|\bsouth dakota\b|"
    r"\btennessee\b|\btexas\b|\butah\b|\bvermont\b|\bvirginia\b|"
    r"\bwashington state\b|\bwest virginia\b|\bwisconsin\b|\bwyoming\b",
    re.IGNORECASE,
)

# Two-letter codes, case-sensitive, excluding ambiguous words (IN, OR, ME…).
US_STATE_CODES_RE = re.compile(
    r"(?<![A-Za-z])(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|KS|KY|MD|MA|MI|MN|"
    r"MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|"
    r"WI|WY|DC)(?![A-Za-z])"
)

# Major US cities used only to resolve city-only postings such as
# "San Francisco" (no state/country text).
US_CITIES_RE = re.compile(
    r"\bsan francisco\b|\bnew york city\b|\bseattle\b|\baustin\b|\bboston\b|"
    r"\bchicago\b|\blos angeles\b|\bsan diego\b|\bsan jose\b|\bdenver\b|"
    r"\batlanta\b|\bdallas\b|\bhouston\b|\bmiami\b|\bphiladelphia\b|"
    r"\bphoenix\b|\bportland\b|\bpittsburgh\b|\bminneapolis\b|\bdetroit\b|"
    r"\braleigh\b|\bcharlotte\b|\bnashville\b|\bsalt lake city\b|\blas vegas\b|"
    r"\bsacramento\b|\birvine\b|\bpalo alto\b|\bmountain view\b|\bmenlo park\b|"
    r"\bsunnyvale\b|\bsanta clara\b|\bcupertino\b|\bredmond\b|\bbellevue\b|"
    r"\bbrooklyn\b|\bqueens\b|\bjersey city\b|\barlington\b|\balexandria\b|"
    r"\breston\b|\bbethesda\b",
    re.IGNORECASE,
)

# Recognized non-US countries, regions and cities.  Any match rejects the
# posting, even when the US is also listed.  A multi-country row such as
# "Remote (US or Canada)" therefore never reaches the board.
NON_US_RE = re.compile(
    r"\bcanada\b|\btoronto\b|\bvancouver\b|\bmontreal\b|\bottawa\b|"
    r"\buk\b|\bunited kingdom\b|\bengland\b|\bscotland\b|\bwales\b|\blondon\b|"
    r"\bireland\b|\bdublin\b|\bgermany\b|\bdeutschland\b|\bberlin\b|\bmunich\b|"
    r"\bhamburg\b|\bfrance\b|\bparis\b|\bnetherlands\b|\bamsterdam\b|\bbelgium\b|"
    r"\bspain\b|\bmadrid\b|\bportugal\b|\blisbon\b|\bitaly\b|\bmilan\b|\brome\b|"
    r"\bpoland\b|\bwarsaw\b|\bkrakow\b|\bromania\b|\bbucharest\b|\bhungary\b|"
    r"\bbulgaria\b|\bsofia\b|\bczech\b|\bprague\b|\baustria\b|\bvienna\b|"
    r"\bswitzerland\b|\bzurich\b|\bgeneva\b|\bsweden\b|\bstockholm\b|"
    r"\bnorway\b|\boslo\b|\bdenmark\b|\bcopenhagen\b|\bfinland\b|\bhelsinki\b|"
    r"\bukraine\b|\bkyiv\b|\bgreece\b|\bathens\b|\bestonia\b|\blatvia\b|"
    r"\blithuania\b|\bserbia\b|\bslovakia\b|\bslovenia\b|\bcroatia\b|"
    r"\beurope\b|\bemea\b|\beu\b|\bindia\b|\bbangalore\b|\bbengaluru\b|"
    r"\bmumbai\b|\bdelhi\b|\bhyderabad\b|\bpune\b|\bchennai\b|\bgurgaon\b|"
    r"\bnoida\b|\bsingapore\b|\bjapan\b|\btokyo\b|\bosaka\b|\bsouth korea\b|"
    r"\bseoul\b|\bchina\b|\bbeijing\b|\bshanghai\b|\bshenzhen\b|\bhong kong\b|"
    r"\btaiwan\b|\btaipei\b|\baustralia\b|\bsydney\b|\bmelbourne\b|\bbrisbane\b|"
    r"\bperth\b|\bnew zealand\b|\bauckland\b|\bapac\b|\bbrazil\b|\bsao paulo\b|"
    r"\bargentina\b|\bbuenos aires\b|\bchile\b|\bcolombia\b|\bbogota\b|"
    r"\bmexico\b|\bmexico city\b|\bguadalajara\b|\bcosta rica\b|\bguatemala\b|"
    r"\bpanama\b|\bperu\b|\blima\b|\buruguay\b|\blatam\b|\blatin america\b|"
    r"\bsouth america\b|\bcentral america\b|\bdubai\b|\buae\b|\bisrael\b|"
    r"\btel aviv\b|\bsaudi arabia\b|\bqatar\b|\bsouth africa\b|\bnigeria\b|"
    r"\blagos\b|\bkenya\b|\begypt\b|\bcairo\b|\bphilippines\b|\bmanila\b|"
    r"\bvietnam\b|\bho chi minh\b|\bthailand\b|\bbangkok\b|\bindonesia\b|"
    r"\bjakarta\b|\bmalaysia\b|\bkuala lumpur\b|\bpakistan\b|\bkarachi\b|"
    r"\blahore\b|\bbangladesh\b|\bnepal\b|\bsri lanka\b",
    re.IGNORECASE,
)

# Description evidence that explicitly confirms US eligibility when a
# location is ambiguous (bare "Remote", "Worldwide", "North America").
US_DESCRIPTION_EVIDENCE = re.compile(
    r"united states"
    r"|\bu\.s\."
    r"|\busa\b"
    r"|\(\s*u\.?s\.?a?\s*\)"
    r"|\bus[- ](?:based|only|remote|citizens?|persons?|permanent|"
    r"candidates?|employees?|team|offices?|customers?|residents?|workers?)"
    r"|\b(?:in|within|across|from|throughout|anywhere in|based in|"
    r"located in|living in|residing in)\s+the\s+u\.?s\.?a?\b"
    r"|\bremote(?:ly)?\s+(?:in|within|across|from)\s+(?:the\s+)?u\.?s\.?a?\b",
    re.IGNORECASE,
)


def has_non_us_marker(text: str) -> bool:
    return NON_US_RE.search(text or "") is not None


# Bare city names in NON_US_RE that also occur in the US ("Dublin, CA",
# "London, KY").  Only an explicit US state qualifier immediately after the
# city rescues these; every other non-US marker still wins.
AMBIGUOUS_NON_US_CITIES: tuple[str, ...] = (
    "london",
    "paris",
    "dublin",
    "lima",
    "rome",
    "milan",
    "vienna",
    "athens",
    "perth",
    "panama",
    "delhi",
)

_AMBIGUOUS_CITIES_PATTERN = "|".join(AMBIGUOUS_NON_US_CITIES)

_US_STATE_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|KS|KY|MD|MA|MI|MN|"
    "MS|MO|MT|NE|NV|NH|NJ|NM|NY|NC|ND|OH|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|"
    "WI|WY|DC"
)

# "City, ST" / "City, Full State" for the ambiguous names above.  The optional
# middle word covers "Panama City, FL" and "Perth Amboy, NJ".  State codes are
# matched case-sensitively so a lowercase "ca" never counts as California.
_AMBIGUOUS_CITY_US_RE = re.compile(
    rf"(?i:\b(?:{_AMBIGUOUS_CITIES_PATTERN})\b)"
    r"(?:\s+[A-Z][A-Za-z.'-]*)?\s*,\s*"
    rf"(?:{_US_STATE_CODES}|(?i:{US_STATES_RE.pattern}))"
)


def _non_us_matches(text: str) -> list[str]:
    return [match.group(0).lower() for match in NON_US_RE.finditer(text or "")]


def _only_ambiguous_cities(matches: list[str]) -> bool:
    return bool(matches) and all(
        marker in AMBIGUOUS_NON_US_CITIES for marker in matches
    )


def has_us_marker(text: str) -> bool:
    value = text or ""
    if US_MARKERS_RE.search(value):
        return True
    if US_STATES_RE.search(value) or US_STATE_CODES_RE.search(value):
        return True
    return US_CITIES_RE.search(value) is not None


def is_strict_us_location(location: str) -> bool:
    """True only when the location text establishes US eligibility.

    Any recognized non-US country/region/city rejects the posting, even if
    the US is also listed.  A bare US city name only rescues an ambiguous
    non-US city when an explicit US state follows it ("Dublin, CA").
    """
    verdict, _ = strict_us_verdict(location, "")
    return verdict == "us"


def strict_us_verdict(location: str, description: str = "") -> tuple[str, str]:
    """``("us"|"not_us"|"unverified", reason)`` with default-deny."""
    text = (location or "").strip()
    if text:
        matches = _non_us_matches(text)
        if matches:
            if _only_ambiguous_cities(matches) and _AMBIGUOUS_CITY_US_RE.search(text):
                return "us", "ambiguous city qualified by a US state"
            return "not_us", "location includes a non-US country or region"
        if has_us_marker(text):
            return "us", "explicit US designation in the location"
    if description and US_DESCRIPTION_EVIDENCE.search(description):
        return "us", "US eligibility explicitly confirmed in the description"
    return "unverified", "US eligibility could not be confirmed"


# ---------------------------------------------------------------------------
# Title relevance (security roles)
# ---------------------------------------------------------------------------

# Strong security titles.  Matched against the title only; the department is
# a separate signal below.
RELEVANCE_STRONG = re.compile(
    r"\b(app(lication)?\s*sec(urity)?|product\s+security|cloud\s+security|"
    r"(infra(structure)?|platform|network|endpoint|ai|detection|vulnerability|offensive)\s+security|"
    r"security\s+(engineer|engineering|analyst|researcher|research|architect|operations|automation|response)|"
    r"devsecops|secops|cyber\s*security|infosec|detection\s+(and|&)\s+response|"
    r"(threat|incident|vulnerability)\s+(detection|response|hunt\w*|intel\w*|research\w*|management)|"
    r"red\s+team|pen(etration)?[\s-]?test\w*|dfir|malware|soc\s+(analyst|engineer))\b",
    re.IGNORECASE,
)

# A loose signal.  Kept separate so a "Security" department string can
# promote a weak title without every "security" substring becoming strong.
RELEVANCE_WEAK = re.compile(
    r"security|cyber|detect|threat|vulnerab|incident|\bsoc\b", re.IGNORECASE
)

# Non-engineering roles that often carry a security-adjacent keyword.  This
# wins over STRONG: "Account Executive, Security" is still a sales role.
RELEVANCE_NEGATIVE = re.compile(
    r"\b(account\s+(executive|manager)|sales|business\s+development|sdr|bdr|"
    r"recruit\w*|sourcer|talent|customer\s+success|marketing|counsel|legal|"
    r"paralegal|accountant|payroll|physical\s+security|security\s+guard|facilit\w*)\b",
    re.IGNORECASE,
)

_SECURITY_DEPARTMENT_RE = re.compile(
    r"security|cyber|detection|threat|offensive|red\s*team", re.IGNORECASE
)


def relevance_verdict(title: str, department: str = "") -> tuple[str, str]:
    """``("strong"|"weak"|"irrelevant", reason)`` for one posting.

    Order is deliberate: a negative title wins even when a strong term also
    matches, then a strong title, then a security department (which promotes
    a plain title such as "Software Engineer"), then a weak title signal.
    """
    text = title or ""
    if RELEVANCE_NEGATIVE.search(text):
        return "irrelevant", "negative title term"
    if RELEVANCE_STRONG.search(text):
        return "strong", "strong security title"
    if department and _SECURITY_DEPARTMENT_RE.search(department):
        return "strong", "security department"
    if RELEVANCE_WEAK.search(text):
        return "weak", "weak security title signal"
    return "irrelevant", "no security title or department signal"
