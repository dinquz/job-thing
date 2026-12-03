"""Explainable job matching for Milestone 3.

Two layers are deliberately kept apart:

* **Deterministic rules** decide hard eligibility (authorization, location,
  workplace, employment type, salary, keywords, companies, seniority ceiling)
  and produce the qualification evidence used for the score.
* **The local model** interprets the description and the candidate's
  experience.  Its answer is validated; it can lower or raise relevance, but it
  can never turn an ineligible job into an eligible one or mark a requirement
  met without candidate evidence.

Matches are cached in ``job_matches`` under an input hash.  Any change to the
profile, preferences, or job content changes the hash, so the next request
recomputes instead of serving a stale explanation.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.models import (
    Job,
    JobMatch,
    MatchPreferences as MatchPreferencesRow,
    VerifiedFact,
)
from backend.services import match_llm
from backend.services.llm_client import LLMError, LLMNotConfigured, LLMOutputInvalid, LLMUnavailable
from backend.services.profile_service import (
    get_approved_answers,
    get_or_create_profile,
    profile_to_dict,
)

MATCH_ENGINE_VERSION = "m3.1"
PREFERENCES_ID = 1

CONFIRMED = "confirmed"
MISSING = "missing"
UNKNOWN = "unknown"

SENIORITY_ORDER = {
    "intern": 0,
    "junior": 1,
    "mid": 2,
    "senior": 3,
    "staff": 4,
    "principal": 5,
    "manager": 4,
    "director": 5,
    "executive": 6,
}
SENIORITY_LABELS = {
    "intern": "Intern",
    "junior": "Junior",
    "mid": "Mid-level",
    "senior": "Senior",
    "staff": "Staff",
    "principal": "Principal",
    "manager": "Manager",
    "director": "Director",
    "executive": "Executive",
}
MAX_SENIORITY_VALUES = set(SENIORITY_ORDER)

WORKPLACE_ALIASES = {
    "remote": "remote",
    "fully remote": "remote",
    "work from home": "remote",
    "wfh": "remote",
    "hybrid": "hybrid",
    "on-site": "onsite",
    "onsite": "onsite",
    "on site": "onsite",
    "office": "onsite",
    "in-office": "onsite",
}

# Words that describe a requirement but do not identify a skill on their own.
_QUALIFICATION_STOPWORDS = {
    "a", "an", "and", "or", "the", "of", "in", "to", "with", "for", "on", "at",
    "by", "from", "as", "is", "are", "be", "been", "being", "must", "should",
    "have", "has", "had", "strong", "excellent", "good", "great", "solid",
    "deep", "proven", "demonstrated", "ability", "able", "knowledge",
    "experience", "experienced", "year", "years", "yr", "yrs", "work",
    "working", "using", "use", "plus", "preferred", "required", "requirement",
    "requirements", "skill", "skills", "familiarity", "familiar", "proficiency",
    "proficient", "understanding", "background", "related", "such", "etc",
    "including", "other", "new", "team", "teams", "role", "position",
    "candidate", "you", "your", "we", "our", "will", "can", "may", "also",
    "well", "minimum", "least", "at", "within", "across", "including", "like",
    "strongly", "highly", "prefer", "nice", "bonus", "desired", "ideally",
    "responsible", "responsibilities", "duties", "qualifications", "you'll",
    "looking", "join", "help", "build", "building", "develop", "developing",
    "maintain", "maintaining", "support", "supporting", "ensure", "ensuring",
    "collaborate", "collaborating", "communication", "teamwork", "leadership",
    "problem", "solving", "analytical", "attention", "detail", "self",
    "motivated", "fast", "paced", "environment", "excellent", "written",
    "verbal", "interpersonal", "organizational", "time", "management",
    "degree", "field", "equivalent", "practical", "hands", "hand", "on",
}

_GENERIC_QUALIFICATION_TERMS = {
    "communication", "teamwork", "leadership", "collaboration", "analytical",
    "problem", "solving", "detail", "organized", "interpersonal", "written",
    "verbal", "self", "motivated", "fast", "paced", "adaptable", "curious",
}

_REQUIRED_CUES = (
    "required", "requirements", "must have", "must-have", "minimum",
    "you have", "you bring", "qualifications", "what you'll need",
    "what you need", "basic qualifications",
)
_PREFERRED_CUES = (
    "preferred", "nice to have", "nice-to-have", "bonus", "plus", "desired",
    "ideally", "preferred qualifications", "good to have",
)

_SPONSORSHIP_DENIED = (
    "no sponsorship", "not able to sponsor", "unable to sponsor",
    "will not sponsor", "cannot sponsor", "can not sponsor", "does not sponsor",
    "doesn't sponsor", "without sponsorship", "sponsorship is not available",
    "sponsorship not available", "not offer sponsorship", "no visa sponsorship",
)
_CITIZENSHIP_REQUIRED = (
    "must be a u.s. citizen", "must be a us citizen", "must be a united states citizen",
    "u.s. citizenship required", "us citizenship required", "citizenship is required",
    "citizen only", "u.s. citizen only", "us citizen only",
)
_CLEARANCE_REQUIRED = (
    "active security clearance", "active secret clearance", "active top secret clearance",
    "top secret clearance", "secret clearance required", "security clearance required",
    "must have a clearance", "must possess a clearance", "active ts/sci", "ts/sci required",
    "ts/sci clearance",
)

_NEGATION_WORDS = re.compile(
    r"\b(no|not|without|never|cannot|can't|don't|doesn't|isn't|aren't|won't)\b"
)
_NEGATION_AFTER = re.compile(
    r"\b(not\s+(required|needed|necessary|a\s+requirement)|"
    r"isn't\s+required|aren't\s+required|no\s+experience\s+(required|needed))\b"
)


class MatchPreferences(BaseModel):
    """User-adjustable thresholds and hard preferences."""

    model_config = ConfigDict(extra="ignore")

    min_score: int = Field(default=60, ge=0, le=100)
    remote_only: bool = False
    workplace_types: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    employment_types: list[str] = Field(default_factory=list)
    required_keywords: list[str] = Field(default_factory=list)
    excluded_keywords: list[str] = Field(default_factory=list)
    included_companies: list[str] = Field(default_factory=list)
    excluded_companies: list[str] = Field(default_factory=list)
    min_salary: int | None = Field(default=None, ge=0)
    max_seniority: str = ""


class MatchModelInvalid(RuntimeError):
    """The local model answered with malformed match output."""


@dataclass
class QualificationResult:
    qualification: str
    status: str
    evidence: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "qualification": self.qualification,
            "status": self.status,
            "evidence": self.evidence,
        }


@dataclass
class RuleEvaluation:
    failures: list[dict[str, str]] = field(default_factory=list)
    downranks: list[dict[str, str]] = field(default_factory=list)
    infos: list[dict[str, str]] = field(default_factory=list)
    confirmed: list[QualificationResult] = field(default_factory=list)
    missing_required: list[QualificationResult] = field(default_factory=list)
    missing_preferred: list[QualificationResult] = field(default_factory=list)
    unknown: list[QualificationResult] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    skill_matches: list[str] = field(default_factory=list)
    skill_fraction: float = 0.0
    required: list[str] = field(default_factory=list)
    preferred: list[str] = field(default_factory=list)
    seniority: dict[str, Any] = field(default_factory=dict)
    rule_score: int = 0
    eligibility: str = "eligible"

    @property
    def reasons(self) -> list[dict[str, str]]:
        return [*self.failures, *self.downranks, *self.infos]

    @property
    def blocked(self) -> bool:
        return bool(self.failures)

    @property
    def confirmed_required(self) -> list[QualificationResult]:
        required_keys = {item.lower() for item in self.required}
        return [item for item in self.confirmed if item.qualification.lower() in required_keys]

    @property
    def confirmed_preferred(self) -> list[QualificationResult]:
        preferred_keys = {item.lower() for item in self.preferred}
        return [item for item in self.confirmed if item.qualification.lower() in preferred_keys]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Preferences
# ---------------------------------------------------------------------------


def _clean_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw: Iterable[Any] = re.split(r"[,;\n]+", value)
    elif isinstance(value, (list, tuple, set)):
        raw = value
    else:
        raw = [value]
    result: list[str] = []
    seen: set[str] = set()
    for item in raw:
        text = str(item).strip()
        if not text:
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def _clean_workplace(value: Any) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in _clean_list(value):
        normalized = WORKPLACE_ALIASES.get(item.strip().lower(), item.strip().lower())
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def _loads(value: str | None, fallback: Any) -> Any:
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError):
        return fallback
    return parsed


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def get_preferences(session: Session) -> MatchPreferences:
    """Return the single preferences row, creating defaults on first use."""
    row = session.get(MatchPreferencesRow, PREFERENCES_ID)
    if row is None:
        row = MatchPreferencesRow(id=PREFERENCES_ID)
        session.add(row)
        session.commit()
        session.refresh(row)
    return MatchPreferences(
        min_score=row.min_score,
        remote_only=bool(row.remote_only),
        workplace_types=_clean_workplace(_loads(row.workplace_types_json, [])),
        locations=_clean_list(_loads(row.locations_json, [])),
        employment_types=_clean_list(_loads(row.employment_types_json, [])),
        required_keywords=_clean_list(_loads(row.required_keywords_json, [])),
        excluded_keywords=_clean_list(_loads(row.excluded_keywords_json, [])),
        included_companies=_clean_list(_loads(row.included_companies_json, [])),
        excluded_companies=_clean_list(_loads(row.excluded_companies_json, [])),
        min_salary=row.min_salary,
        max_seniority=(row.max_seniority or "").strip().lower(),
    )


def save_preferences(session: Session, payload: MatchPreferences | dict[str, Any]) -> MatchPreferences:
    """Persist preferences.  Invalid values are rejected before storage."""
    data = payload.model_dump() if isinstance(payload, MatchPreferences) else dict(payload)
    model = MatchPreferences.model_validate(data)
    if model.max_seniority and model.max_seniority not in MAX_SENIORITY_VALUES:
        raise ValueError(
            "max_seniority must be one of: "
            + ", ".join(sorted(MAX_SENIORITY_VALUES))
        )

    row = session.get(MatchPreferencesRow, PREFERENCES_ID)
    if row is None:
        row = MatchPreferencesRow(id=PREFERENCES_ID)
        session.add(row)
    row.min_score = model.min_score
    row.remote_only = model.remote_only
    row.workplace_types_json = _dumps(_clean_workplace(model.workplace_types))
    row.locations_json = _dumps(_clean_list(model.locations))
    row.employment_types_json = _dumps(_clean_list(model.employment_types))
    row.required_keywords_json = _dumps(_clean_list(model.required_keywords))
    row.excluded_keywords_json = _dumps(_clean_list(model.excluded_keywords))
    row.included_companies_json = _dumps(_clean_list(model.included_companies))
    row.excluded_companies_json = _dumps(_clean_list(model.excluded_companies))
    row.min_salary = model.min_salary
    row.max_seniority = model.max_seniority
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return get_preferences(session)


def preferences_to_dict(prefs: MatchPreferences) -> dict[str, Any]:
    return prefs.model_dump()


# ---------------------------------------------------------------------------
# Text matching helpers
# ---------------------------------------------------------------------------


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def _term_pattern(term: str) -> re.Pattern[str]:
    parts = [re.escape(part) for part in term.strip().split()]
    body = r"\s+".join(parts)
    return re.compile(rf"(?<![a-z0-9]){body}(?![a-z0-9])", re.IGNORECASE)


def _occurrences(text: str, term: str) -> list[tuple[int, int]]:
    if not term or not text:
        return []
    return [(match.start(), match.end()) for match in _term_pattern(term).finditer(text)]


def _is_negated(text: str, start: int, end: int) -> bool:
    before = text[max(0, start - 45):start].lower()
    after = text[end:end + 45].lower()
    if _NEGATION_WORDS.search(before[-32:]):
        return True
    if _NEGATION_AFTER.search(after[:40]):
        return True
    return False


def mentions(text: str, term: str) -> bool:
    """True when ``term`` appears as a real, non-negated mention."""
    return any(
        not _is_negated(text, start, end) for start, end in _occurrences(text, term)
    )


def _mentions_any(text: str, terms: Iterable[str]) -> list[str]:
    return [term for term in terms if mentions(text, term)]


def _split_skills(value: str | None) -> list[str]:
    if not value:
        return []
    return _clean_list(re.split(r"[,;|\n/]+", value))


def _clean_qualification_item(item: str) -> str:
    text = re.sub(r"^\s*(?:[-*•·–—]|\d+[.)])\s*", "", item or "")
    text = re.sub(r"\s+", " ", text).strip(" .;:")
    return text


def _split_qualification_text(text: str) -> list[str]:
    if not text:
        return []
    parts = re.split(r"[\n;•·,]+|(?<=[.!?])\s+", text)
    items: list[str] = []
    seen: set[str] = set()
    for part in parts:
        item = _clean_qualification_item(part)
        item = re.sub(r"^(?:and|or)\s+", "", item, flags=re.IGNORECASE).strip()
        if len(item) < 2 or len(item) > 300:
            continue
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        items.append(item)
    return items


_SECTION_HEADINGS = {
    "requirements",
    "required qualifications",
    "basic qualifications",
    "minimum qualifications",
    "preferred qualifications",
    "nice to have",
    "bonus points",
    "you have",
    "you bring",
    "what you'll need",
    "what you need",
    "qualifications",
}


def _description_qualifications(description: str) -> tuple[list[str], list[str]]:
    """Conservative extraction from description sections and bullet lines."""
    required: list[str] = []
    preferred: list[str] = []
    section: str | None = None
    for raw_line in (description or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        normalized_line = low.strip(" :")
        heading = len(line) <= 90 and (
            normalized_line in _SECTION_HEADINGS
            or (low.endswith(":") and any(cue in low for cue in _REQUIRED_CUES + _PREFERRED_CUES))
        )
        if heading:
            if any(cue in low for cue in _PREFERRED_CUES):
                section = "preferred"
                continue
            if any(cue in low for cue in _REQUIRED_CUES):
                section = "required"
                continue
        item = _clean_qualification_item(line)
        if len(item) < 2 or len(item) > 300:
            continue
        if section == "preferred":
            preferred.append(item)
        elif section == "required":
            required.append(item)
        elif any(cue in low for cue in _PREFERRED_CUES):
            preferred.append(item)
        elif any(cue in low for cue in _REQUIRED_CUES):
            required.append(item)
    return _dedupe_items(required), _dedupe_items(preferred)


def _dedupe_items(items: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = _clean_qualification_item(item)
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def extract_qualifications(job: Job) -> tuple[list[str], list[str]]:
    """Required/preferred qualifications, source-stated first.

    The job's own fields are authoritative.  Description extraction only fills
    a missing side, and never invents a requirement that is not in the text.
    """
    required = _split_qualification_text(job.required_qualifications or "")
    preferred = _split_qualification_text(job.preferred_qualifications or "")
    parsed_required, parsed_preferred = _description_qualifications(job.description_text or "")
    if not required:
        required = parsed_required
    if not preferred:
        preferred = parsed_preferred
    preferred_keys = {item.lower() for item in required}
    preferred = [item for item in preferred if item.lower() not in preferred_keys]
    return required, preferred


def _qualification_terms(item: str) -> list[str]:
    terms = re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]*", item or "")
    result: list[str] = []
    seen: set[str] = set()
    for term in terms:
        low = term.lower()
        if len(low) < 2 or low in _QUALIFICATION_STOPWORDS or low in seen:
            continue
        seen.add(low)
        result.append(term)
    return result[:12]


def assess_qualification(
    item: str, candidate_text: str, candidate_skills: list[str]
) -> QualificationResult:
    """Deterministically label a qualification from candidate evidence."""
    terms = _qualification_terms(item)
    if not terms:
        return QualificationResult(item, UNKNOWN, "No specific skill could be evaluated")

    # A whole-phrase match is the strongest evidence.
    if len(item) <= 80 and mentions(candidate_text, item):
        return QualificationResult(item, CONFIRMED, f"Profile mentions “{item}”")

    for term in terms:
        if mentions(candidate_text, term):
            return QualificationResult(item, CONFIRMED, f"Profile mentions “{term}”")

    for skill in candidate_skills:
        if any(mentions(skill, term) or mentions(term, skill) for term in terms):
            return QualificationResult(item, CONFIRMED, f"Skill list includes “{skill}”")

    if all(term.lower() in _GENERIC_QUALIFICATION_TERMS for term in terms):
        return QualificationResult(
            item, UNKNOWN, "Generic requirement; the profile does not confirm or deny it"
        )
    return QualificationResult(item, MISSING, "No candidate evidence found")


def _parse_years_required(text: str) -> int | None:
    patterns = (
        r"(\d{1,2})\s*\+?\s*(?:years|yrs)\s+(?:of\s+)?(?:relevant\s+|professional\s+|industry\s+)?experience",
        r"(?:minimum|at least)\s+(?:of\s+)?(\d{1,2})\s*\+?\s*(?:years|yrs)",
        r"(\d{1,2})\s*\+?\s*(?:years|yrs)\s+(?:in|with|building|developing|working)",
    )
    values: list[int] = []
    low = _normalize_text(text)
    for pattern in patterns:
        values.extend(int(value) for value in re.findall(pattern, low))
    return max(values) if values else None


def parse_salary(text: str) -> tuple[int | None, int | None]:
    """Parse a salary string into an annual range; unknown stays unknown."""
    if not text:
        return None, None
    low = text.lower().replace(",", "")
    hourly = any(marker in low for marker in ("hour", "/hr", "per hr", "hourly"))
    numbers: list[float] = []
    for match in re.finditer(r"(\d+(?:\.\d+)?)\s*(k)?", low):
        value = float(match.group(1))
        if match.group(2):
            value *= 1000
        if value < 1:
            continue
        if hourly:
            value *= 2080
        elif value < 1000:
            # A bare small number in a salary field is ambiguous; do not guess.
            continue
        numbers.append(value)
    if not numbers:
        return None, None
    low_value = int(min(numbers))
    high_value = int(max(numbers))
    return low_value, high_value


def _normalize_workplace(job: Job) -> str:
    raw = (job.workplace_type or "").strip().lower()
    if raw:
        for key, value in WORKPLACE_ALIASES.items():
            if key in raw:
                return value
    if job.remote:
        return "remote"
    return ""


def _company_matches(company: str, names: Iterable[str]) -> bool:
    haystack = _normalize_text(company)
    for name in names:
        needle = _normalize_text(name)
        if not needle:
            continue
        if needle == haystack:
            return True
        if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack):
            return True
    return False


def _detect_level(title: str) -> str:
    low = _normalize_text(title)
    if any(word in low for word in ("chief", "cto", "ceo", "coo", "cfo", "vp", "vice president", "head of", "president")):
        return "executive"
    if "director" in low:
        return "director"
    if "manager" in low or "supervisor" in low:
        return "manager"
    if any(word in low for word in ("principal", "distinguished", "fellow")):
        return "principal"
    if "staff" in low:
        return "staff"
    if re.search(r"\b(senior|sr\.?|lead)\b", low):
        return "senior"
    if any(word in low for word in ("intern", "internship", "entry level", "entry-level", "graduate", "new grad")):
        return "intern"
    if re.search(r"\b(junior|jr\.?|associate)\b", low):
        return "junior"
    return "mid"


def _candidate_level(title: str, years: float | None) -> str:
    level = _detect_level(title or "")
    if level != "mid":
        return level
    if years is None:
        return "mid"
    if years >= 10:
        return "staff"
    if years >= 7:
        return "senior"
    if years >= 3:
        return "mid"
    return "junior"


def _reason(code: str, label: str, severity: str, detail: str = "") -> dict[str, str]:
    return {"code": code, "label": label, "severity": severity, "detail": detail}


# ---------------------------------------------------------------------------
# Profile and job context
# ---------------------------------------------------------------------------


def profile_snapshot_for_match(session: Session) -> dict[str, Any]:
    """Profile, approved answers, and verified facts used by matching/caching."""
    profile, _ = get_or_create_profile(session)
    facts = session.scalars(select(VerifiedFact).order_by(VerifiedFact.id)).all()
    return {
        "profile": profile_to_dict(profile),
        "approved_answers": get_approved_answers(session),
        "facts": [
            {
                "type": fact.fact_type,
                "value": fact.fact_value,
                "verified": bool(fact.verified),
                "source": fact.source,
            }
            for fact in facts
        ],
    }


def _candidate_context(snapshot: dict[str, Any]) -> dict[str, Any]:
    profile = snapshot.get("profile", {})
    facts = snapshot.get("facts", [])
    answers = snapshot.get("approved_answers", {})
    skill_values: list[str] = []
    for raw in (profile.get("skills"),):
        skill_values.extend(_split_skills(raw))
    for fact in facts:
        if str(fact.get("type", "")).lower() in {"skill", "skills"}:
            skill_values.extend(_split_skills(fact.get("value")))
    skills = _clean_list(skill_values)

    evidence_parts = [
        profile.get("current_title"),
        profile.get("current_company"),
        profile.get("professional_summary"),
        profile.get("skills"),
        profile.get("highest_degree"),
        profile.get("field_of_study"),
        profile.get("university"),
        profile.get("desired_salary"),
        profile.get("work_preference"),
        profile.get("city"),
        profile.get("state"),
        profile.get("country"),
        " ".join(answers.values()),
        " ".join(str(fact.get("value") or "") for fact in facts),
    ]
    evidence_text = _normalize_text(" ".join(part for part in evidence_parts if part))

    years_raw = profile.get("years_experience")
    try:
        years = float(years_raw) if years_raw is not None else None
    except (TypeError, ValueError):
        years = None

    return {
        "current_title": profile.get("current_title"),
        "current_company": profile.get("current_company"),
        "profile_updated_at": profile.get("updated_at"),
        "years_experience": years,
        "skills": skills,
        "professional_summary": profile.get("professional_summary"),
        "highest_degree": profile.get("highest_degree"),
        "field_of_study": profile.get("field_of_study"),
        "university": profile.get("university"),
        "location": {
            "city": profile.get("city"),
            "state": profile.get("state"),
            "country": profile.get("country"),
        },
        "desired_salary": profile.get("desired_salary"),
        "work_preference": profile.get("work_preference"),
        "willing_to_relocate": bool(profile.get("willing_to_relocate")),
        "approved_answers": answers,
        "verified_facts": [
            {"type": fact.get("type"), "value": fact.get("value")}
            for fact in facts
            if fact.get("value")
        ],
        "evidence_text": evidence_text,
    }


def _job_context(job: Job) -> dict[str, Any]:
    return {
        "id": job.id,
        "title": job.title,
        "company": job.company,
        "location": job.location,
        "remote": bool(job.remote),
        "workplace_type": job.workplace_type,
        "employment_type": job.employment_type,
        "salary": job.salary,
        "department": job.department,
        "description": job.description_text,
        "required_qualifications": job.required_qualifications,
        "preferred_qualifications": job.preferred_qualifications,
        "url": job.url,
        "source": job.source,
        "is_open": bool(job.is_open),
    }


def _input_hash(
    candidate: dict[str, Any], job: dict[str, Any], prefs: MatchPreferences
) -> str:
    payload = {
        "engine": MATCH_ENGINE_VERSION,
        "candidate": candidate,
        "job": job,
        "preferences": prefs.model_dump(),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Deterministic rules
# ---------------------------------------------------------------------------


def evaluate_rules(
    job: Job,
    candidate: dict[str, Any],
    prefs: MatchPreferences,
) -> RuleEvaluation:
    """Apply hard eligibility rules and build deterministic evidence/score."""
    result = RuleEvaluation()
    required, preferred = extract_qualifications(job)
    result.required = required
    result.preferred = preferred
    evidence = candidate.get("evidence_text", "")
    skills = candidate.get("skills", [])
    job_text = _normalize_text(
        " ".join(
            [
                job.title,
                job.company,
                job.location,
                job.department,
                job.employment_type,
                job.salary,
                job.description_text,
                job.required_qualifications,
                job.preferred_qualifications,
                " ".join(item for item in required + preferred),
            ]
        )
    )

    # --- Authorization -----------------------------------------------------
    answers = candidate.get("approved_answers", {}) or {}
    authorization = _normalize_text(
        " ".join(
            [
                str(answers.get("work_authorization", "")),
                str(answers.get("sponsorship_required", "")),
                str(answers.get("citizenship", "")),
                str(answers.get("security_clearance", "")),
            ]
        )
    )
    needs_sponsorship = False
    auth_answer = _normalize_text(str(answers.get("work_authorization", "")))
    sponsor_answer = _normalize_text(str(answers.get("sponsorship_required", "")))
    if auth_answer.startswith("no") or "requires sponsorship" in auth_answer or "need sponsorship" in auth_answer:
        needs_sponsorship = True
    if sponsor_answer.startswith("yes") or "require" in sponsor_answer:
        needs_sponsorship = True
    if needs_sponsorship and any(marker in job_text for marker in _SPONSORSHIP_DENIED):
        result.failures.append(
            _reason(
                "authorization_sponsorship",
                "Job does not offer visa sponsorship",
                "reject",
                "The approved profile says sponsorship is required.",
            )
        )
    elif any(marker in job_text for marker in _SPONSORSHIP_DENIED):
        result.infos.append(
            _reason(
                "authorization_no_sponsorship",
                "No sponsorship offered",
                "info",
                "The job states it will not sponsor; the profile does not require it.",
            )
        )

    if any(marker in job_text for marker in _CITIZENSHIP_REQUIRED):
        citizenship = _normalize_text(str(answers.get("citizenship", "")))
        if citizenship:
            if "citizen" not in citizenship or "non" in citizenship:
                result.failures.append(
                    _reason(
                        "authorization_citizenship",
                        "US citizenship required",
                        "reject",
                        "The approved citizenship answer does not confirm US citizenship.",
                    )
                )
        else:
            result.concerns.append("Job requires US citizenship; no approved answer is on file.")
            result.infos.append(
                _reason(
                    "authorization_unknown",
                    "Citizenship requirement not verified",
                    "info",
                    "Approve a citizenship answer to evaluate this job.",
                )
            )

    if any(marker in job_text for marker in _CLEARANCE_REQUIRED):
        clearance = _normalize_text(str(answers.get("security_clearance", "")))
        if clearance:
            if any(word in clearance for word in ("none", "no ", "not ")):
                result.failures.append(
                    _reason(
                        "authorization_clearance",
                        "Security clearance required",
                        "reject",
                        "The approved clearance answer does not show an active clearance.",
                    )
                )
        else:
            result.concerns.append("Job requires a security clearance; no approved answer is on file.")
            result.infos.append(
                _reason(
                    "authorization_clearance_unknown",
                    "Clearance requirement not verified",
                    "info",
                    "Approve a security-clearance answer to evaluate this job.",
                )
            )

    # --- Location and workplace -------------------------------------------
    workplace = _normalize_workplace(job)
    allowed_workplaces = {item.lower() for item in prefs.workplace_types}
    if prefs.remote_only and workplace != "remote":
        result.failures.append(
            _reason(
                "workplace_not_remote",
                "Not a remote role",
                "reject",
                f"Preference is remote-only; the job is {workplace or 'not labelled remote'}.",
            )
        )
    if allowed_workplaces and workplace and workplace not in allowed_workplaces:
        result.failures.append(
            _reason(
                "workplace_mismatch",
                "Workplace type does not match preferences",
                "reject",
                f"Job is {workplace}; preferences allow {', '.join(sorted(allowed_workplaces))}.",
            )
        )
    elif allowed_workplaces and not workplace:
        result.concerns.append("Workplace type is not stated; the preference could not be checked.")

    locations = [item.lower() for item in prefs.locations]
    if locations:
        location_text = _normalize_text(job.location)
        location_match = any(item in location_text for item in locations)
        remote_allowed = (
            workplace == "remote"
            and (prefs.remote_only or not allowed_workplaces or "remote" in allowed_workplaces)
        )
        if location_match or remote_allowed:
            pass
        elif not location_text:
            result.concerns.append("Job location is not stated; the location preference could not be checked.")
        else:
            result.failures.append(
                _reason(
                    "location_mismatch",
                    "Location does not match preferences",
                    "reject",
                    f"Job location {job.location!r} does not match {', '.join(prefs.locations)}.",
                )
            )

    # --- Employment type ---------------------------------------------------
    if prefs.employment_types:
        job_type = _normalize_text(job.employment_type)
        wanted = [_normalize_text(item) for item in prefs.employment_types]
        if job_type:
            if not any(item in job_type or job_type in item for item in wanted):
                result.failures.append(
                    _reason(
                        "employment_type_mismatch",
                        "Employment type does not match preferences",
                        "reject",
                        f"Job is {job.employment_type!r}; preferences allow {', '.join(prefs.employment_types)}.",
                    )
                )
        else:
            result.concerns.append("Employment type is not stated; the preference could not be checked.")

    # --- Salary ------------------------------------------------------------
    if prefs.min_salary is not None:
        salary_low, salary_high = parse_salary(job.salary)
        if salary_high is None:
            result.concerns.append("Salary is not stated; the salary preference could not be checked.")
            result.infos.append(
                _reason(
                    "salary_unknown",
                    "Salary not stated",
                    "info",
                    f"Minimum requested salary is {prefs.min_salary:,}.",
                )
            )
        elif salary_high < prefs.min_salary:
            result.failures.append(
                _reason(
                    "salary_below_minimum",
                    "Salary is below the configured minimum",
                    "reject",
                    f"Job range {job.salary!r} does not reach {prefs.min_salary:,}.",
                )
            )
        elif salary_low < prefs.min_salary:
            result.downranks.append(
                _reason(
                    "salary_partial",
                    "Salary range only partly meets the minimum",
                    "downrank",
                    f"Job range {job.salary!r} overlaps the {prefs.min_salary:,} minimum.",
                )
            )

    # --- Keywords and companies -------------------------------------------
    for keyword in prefs.required_keywords:
        if not mentions(job_text, keyword):
            result.failures.append(
                _reason(
                    "missing_required_keyword",
                    f"Required keyword not found: {keyword}",
                    "reject",
                    "The keyword is absent or only appears in a negated context.",
                )
            )
    for keyword in prefs.excluded_keywords:
        if mentions(job_text, keyword):
            result.failures.append(
                _reason(
                    "excluded_keyword",
                    f"Excluded keyword found: {keyword}",
                    "reject",
                    "The keyword appears in a non-negated context.",
                )
            )
    if prefs.excluded_companies and _company_matches(job.company, prefs.excluded_companies):
        result.failures.append(
            _reason(
                "excluded_company",
                "Company is excluded",
                "reject",
                f"{job.company!r} matches the excluded-company list.",
            )
        )
    if prefs.included_companies and not _company_matches(job.company, prefs.included_companies):
        result.failures.append(
            _reason(
                "company_not_included",
                "Company is not on the allowed list",
                "reject",
                f"{job.company!r} is not in {', '.join(prefs.included_companies)}.",
            )
        )

    # --- Qualification evidence -------------------------------------------
    for item in required:
        assessment = assess_qualification(item, evidence, skills)
        if assessment.status == CONFIRMED:
            result.confirmed.append(assessment)
        elif assessment.status == MISSING:
            result.missing_required.append(assessment)
            result.concerns.append(f"Missing required evidence: {item}")
            result.downranks.append(
                _reason(
                    "missing_required_qualification",
                    f"Missing required qualification: {item}",
                    "downrank",
                    assessment.evidence,
                )
            )
        else:
            result.unknown.append(assessment)
    for item in preferred:
        assessment = assess_qualification(item, evidence, skills)
        if assessment.status == CONFIRMED:
            result.confirmed.append(assessment)
        elif assessment.status == MISSING:
            result.missing_preferred.append(assessment)
            result.downranks.append(
                _reason(
                    "missing_preferred_qualification",
                    f"Preferred qualification not found: {item}",
                    "downrank",
                    assessment.evidence,
                )
            )
        else:
            result.unknown.append(assessment)

    # --- Skills ------------------------------------------------------------
    result.skill_matches = [skill for skill in skills if mentions(job_text, skill)]
    result.skill_fraction = (
        len(result.skill_matches) / len(skills) if skills else 0.0
    )

    # --- Seniority and experience -----------------------------------------
    job_level = _detect_level(job.title)
    candidate_level = _candidate_level(
        str(candidate.get("current_title") or ""), candidate.get("years_experience")
    )
    years_required = _parse_years_required(job.description_text or "")
    years_have = candidate.get("years_experience")
    result.seniority = {
        "job_level": job_level,
        "job_level_label": SENIORITY_LABELS.get(job_level, job_level),
        "candidate_level": candidate_level,
        "candidate_level_label": SENIORITY_LABELS.get(candidate_level, candidate_level),
        "years_required": years_required,
        "years_experience": years_have,
    }
    job_rank = SENIORITY_ORDER.get(job_level, 2)
    candidate_rank = SENIORITY_ORDER.get(candidate_level, 2)
    if prefs.max_seniority:
        ceiling = SENIORITY_ORDER.get(prefs.max_seniority, 6)
        if job_rank > ceiling:
            result.failures.append(
                _reason(
                    "seniority_ceiling",
                    "Job is above the configured seniority ceiling",
                    "reject",
                    f"Job level is {SENIORITY_LABELS.get(job_level, job_level)}; "
                    f"ceiling is {SENIORITY_LABELS.get(prefs.max_seniority, prefs.max_seniority)}.",
                )
            )
    if job_rank > candidate_rank + 1:
        result.downranks.append(
            _reason(
                "seniority_gap",
                "Job is more senior than the profile",
                "downrank",
                f"Job level is {SENIORITY_LABELS.get(job_level, job_level)}; "
                f"profile reads as {SENIORITY_LABELS.get(candidate_level, candidate_level)}.",
            )
        )
        result.concerns.append("The role may be above the candidate's current level.")
    elif job_rank < candidate_rank - 2:
        result.downranks.append(
            _reason(
                "seniority_below",
                "Job is below the profile's level",
                "downrank",
                f"Job level is {SENIORITY_LABELS.get(job_level, job_level)}; "
                f"profile reads as {SENIORITY_LABELS.get(candidate_level, candidate_level)}.",
            )
        )
    if years_required is not None:
        if years_have is None:
            result.concerns.append(
                f"Job asks for {years_required}+ years; the profile has no years-of-experience value."
            )
            result.infos.append(
                _reason(
                    "experience_unknown",
                    "Experience requirement could not be checked",
                    "info",
                    f"Job asks for {years_required}+ years.",
                )
            )
        elif years_required > float(years_have) + 1:
            result.downranks.append(
                _reason(
                    "experience_gap",
                    "Experience requirement exceeds the profile",
                    "downrank",
                    f"Job asks for {years_required}+ years; profile shows {years_have:g}.",
                )
            )
            result.concerns.append(
                f"Job asks for {years_required}+ years; profile shows {years_have:g}."
            )

    result.eligibility = "ineligible" if result.blocked else "eligible"
    result.rule_score = _rule_score(job, candidate, result, required, preferred)
    return result


def _rule_score(
    job: Job,
    candidate: dict[str, Any],
    evaluation: RuleEvaluation,
    required: list[str],
    preferred: list[str],
) -> int:
    if evaluation.blocked:
        return 0

    skill_component = round(evaluation.skill_fraction * 35)
    required_component = (
        round(35 * len(evaluation.confirmed_required) / len(required))
        if required
        else 18
    )
    preferred_component = (
        round(10 * len(evaluation.confirmed_preferred) / len(preferred))
        if preferred
        else 5
    )
    seniority_codes = {reason["code"] for reason in evaluation.downranks}
    if "seniority_gap" in seniority_codes or "seniority_below" in seniority_codes:
        seniority_component = 5
    elif "experience_gap" in seniority_codes:
        seniority_component = 6
    else:
        seniority_component = 10

    title = _normalize_text(job.title)
    skills = candidate.get("skills", [])
    title_hits = [skill for skill in skills if mentions(title, skill)]
    if title_hits:
        title_component = 10
    else:
        current_title = _normalize_text(str(candidate.get("current_title") or ""))
        words = [word for word in re.split(r"\W+", current_title) if len(word) >= 4]
        title_component = 7 if any(word in title for word in words) else 0

    return max(0, min(100, skill_component + required_component + preferred_component + seniority_component + title_component))


# ---------------------------------------------------------------------------
# Model output validation
# ---------------------------------------------------------------------------


def _provided_qualification_statuses(
    evaluation: RuleEvaluation,
) -> dict[str, QualificationResult]:
    statuses: dict[str, QualificationResult] = {}
    for item in evaluation.confirmed:
        statuses[item.qualification.lower()] = item
    for item in evaluation.missing_required:
        statuses[item.qualification.lower()] = item
    for item in evaluation.missing_preferred:
        statuses[item.qualification.lower()] = item
    for item in evaluation.unknown:
        statuses[item.qualification.lower()] = item
    return statuses


_NOTE_STOPWORDS = _QUALIFICATION_STOPWORDS | {
    "used", "built", "worked", "led", "managed", "developed", "designed",
    "created", "implemented", "delivered", "decade", "decades", "recently",
    "currently", "previously", "strong", "directly", "successfully",
}


def _note_is_grounded(note: str, evidence: str) -> bool:
    """True when a model experience note shares a substantive profile term."""
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9+#.\-]*", note or "")
    substantive = [
        token
        for token in tokens
        if len(token) >= 3 and token.lower() not in _NOTE_STOPWORDS
    ]
    if not substantive:
        return False
    return any(mentions(evidence, token) for token in substantive)


def validate_model_assessment(
    assessment: match_llm.MatchAssessment,
    evaluation: RuleEvaluation,
    candidate_evidence: str,
) -> tuple[list[str], list[str]]:
    """Reconcile model claims with deterministic evidence.

    Returns ``(accepted_experience, validation_concerns)``.  Qualification
    names the model invented are ignored; a model "confirmed" that lacks
    deterministic evidence is downgraded to the deterministic status; and an
    experience note with no profile grounding is dropped instead of stored.
    """
    provided = {item.lower(): item for item in evaluation.required + evaluation.preferred}
    statuses = _provided_qualification_statuses(evaluation)
    concerns: list[str] = []
    for claim in assessment.qualification_assessments:
        key = claim.qualification.strip().lower()
        if key not in provided:
            continue  # model invented or renamed a qualification: ignore it
        deterministic = statuses.get(key)
        if deterministic is None:
            continue
        if claim.status == CONFIRMED and deterministic.status != CONFIRMED:
            concerns.append(
                f"Model claimed “{claim.qualification}” is met, but the profile does not show "
                "evidence; the deterministic assessment is used instead."
            )

    accepted: list[str] = []
    for note in assessment.relevant_experience:
        text = str(note).strip()
        if not text:
            continue
        if _note_is_grounded(text, candidate_evidence):
            accepted.append(text)
        else:
            concerns.append(
                "A model experience note had no matching profile evidence and was ignored."
            )
    return accepted, concerns


# ---------------------------------------------------------------------------
# Persistence and orchestration
# ---------------------------------------------------------------------------


def _persist(
    session: Session,
    job: Job,
    evaluation: RuleEvaluation,
    prefs: MatchPreferences,
    *,
    status: str,
    score: int,
    rule_score: int,
    model_score: int | None,
    model_used: bool,
    model_error: str,
    model_response_id: str | None,
    explanation: str,
    relevant_experience: list[str],
    model_concerns: list[str],
    validation_concerns: list[str],
    input_hash: str,
) -> JobMatch:
    row = session.scalar(select(JobMatch).where(JobMatch.job_id == job.id).limit(1))
    if row is None:
        row = JobMatch(job_id=job.id)
        session.add(row)

    concerns = _dedupe_items([*evaluation.concerns, *model_concerns, *validation_concerns])
    row.status = status
    row.eligibility = evaluation.eligibility
    row.recommended = bool(
        evaluation.eligibility == "eligible" and score >= prefs.min_score and status == "eligible"
    )
    row.score = score
    row.rule_score = rule_score
    row.model_score = model_score
    row.min_score = prefs.min_score
    row.explanation = explanation
    row.reasons_json = _dumps(evaluation.reasons)
    row.required_json = _dumps(evaluation.required)
    row.preferred_json = _dumps(evaluation.preferred)
    row.confirmed_json = _dumps([item.to_dict() for item in evaluation.confirmed])
    row.missing_required_json = _dumps([item.to_dict() for item in evaluation.missing_required])
    row.missing_preferred_json = _dumps([item.to_dict() for item in evaluation.missing_preferred])
    row.unknown_json = _dumps([item.to_dict() for item in evaluation.unknown])
    row.concerns_json = _dumps(concerns)
    row.relevant_experience_json = _dumps(_dedupe_items(relevant_experience)[:20])
    row.skill_matches_json = _dumps(evaluation.skill_matches[:30])
    row.seniority_json = _dumps(evaluation.seniority)
    row.model_used = model_used
    row.model_error = model_error
    row.model_response_id = model_response_id
    row.input_hash = input_hash
    row.engine_version = MATCH_ENGINE_VERSION
    row.updated_at = utcnow()
    session.flush()
    return row


def _explanation(
    job: Job,
    evaluation: RuleEvaluation,
    *,
    score: int,
    status: str,
    model_explanation: str = "",
) -> str:
    if evaluation.blocked:
        labels = "; ".join(reason["label"] for reason in evaluation.failures)
        return (
            f"Rejected by a hard eligibility rule: {labels}. "
            "The model score cannot override a failed hard constraint."
        )
    parts = [f"{score}/100 match for {job.title} at {job.company}."]
    if evaluation.confirmed:
        parts.append(
            "Confirmed: "
            + ", ".join(item.qualification for item in evaluation.confirmed[:6])
            + "."
        )
    if evaluation.missing_required:
        parts.append(
            "Missing required: "
            + ", ".join(item.qualification for item in evaluation.missing_required[:6])
            + "."
        )
    if evaluation.concerns:
        parts.append("Concerns: " + "; ".join(evaluation.concerns[:4]) + ".")
    if status == "below_threshold":
        parts.append("Below the configured minimum match threshold.")
    if model_explanation:
        parts.append(model_explanation.strip())
    return " ".join(parts)[:4000]


def compute_match(
    session: Session,
    job: Job,
    settings: Settings,
    *,
    prefs: MatchPreferences | None = None,
    use_model: bool = True,
    force: bool = False,
) -> dict[str, Any]:
    """Evaluate, cache, and return one job match.

    A cached row is reused only when its input hash still matches.  If the local
    model is configured and returns malformed output, a ``status="error"`` row
    is persisted and :class:`MatchModelInvalid` is raised; the API turns that
    into an explicit 502 rather than inventing a score.
    """
    prefs = prefs or get_preferences(session)
    snapshot = profile_snapshot_for_match(session)
    candidate = _candidate_context(snapshot)
    job_context = _job_context(job)
    cache_input = {
        "candidate": {key: value for key, value in candidate.items() if key != "evidence_text"},
        "job": job_context,
    }
    input_hash = _input_hash(cache_input["candidate"], cache_input["job"], prefs)

    existing = session.scalar(select(JobMatch).where(JobMatch.job_id == job.id).limit(1))
    if existing is not None and not force and existing.input_hash == input_hash and existing.status != "error":
        return match_to_dict(existing)

    evaluation = evaluate_rules(job, candidate, prefs)
    required, preferred = evaluation.required, evaluation.preferred
    model_score: int | None = None
    model_used = False
    model_error = ""
    model_response_id: str | None = None
    model_explanation = ""
    relevant_experience: list[str] = []
    model_concerns: list[str] = []
    validation_concerns: list[str] = []

    if evaluation.eligibility == "eligible" and use_model and settings.llm_configured:
        context = match_llm.build_payload(
            candidate={
                key: value
                for key, value in candidate.items()
                if key not in {"evidence_text", "approved_answers"}
            },
            job=job_context,
            required_qualifications=required,
            preferred_qualifications=preferred,
        )
        try:
            assessment, model_response_id = match_llm.assess_match(context, settings)
            model_used = True
            model_score = assessment.relevance_score
            model_explanation = assessment.explanation
            model_concerns = list(assessment.concerns)
            relevant_experience, validation_concerns = validate_model_assessment(
                assessment, evaluation, candidate.get("evidence_text", "")
            )
        except LLMOutputInvalid as exc:
            model_error = str(exc)
            explanation = (
                f"Local model output was invalid; no model score was produced. "
                f"{evaluation.rule_score}/100 deterministic rule score. Error: {exc}"
            )
            row = _persist(
                session,
                job,
                evaluation,
                prefs,
                status="error",
                score=0,
                rule_score=evaluation.rule_score,
                model_score=None,
                model_used=False,
                model_error=model_error,
                model_response_id=None,
                explanation=explanation,
                relevant_experience=[],
                model_concerns=[],
                validation_concerns=[],
                input_hash=input_hash,
            )
            session.commit()
            session.refresh(row)
            raise MatchModelInvalid(model_error) from exc
        except (LLMUnavailable, LLMNotConfigured, LLMError) as exc:
            model_error = str(exc)

    if evaluation.blocked:
        score = 0
        status = "ineligible"
    else:
        if model_score is not None:
            score = max(0, min(100, round(evaluation.rule_score * 0.7 + model_score * 0.3)))
        else:
            score = evaluation.rule_score
        status = "eligible" if score >= prefs.min_score else "below_threshold"

    explanation = _explanation(
        job,
        evaluation,
        score=score,
        status=status,
        model_explanation=model_explanation,
    )
    row = _persist(
        session,
        job,
        evaluation,
        prefs,
        status=status,
        score=score,
        rule_score=evaluation.rule_score,
        model_score=model_score,
        model_used=model_used,
        model_error=model_error,
        model_response_id=model_response_id,
        explanation=explanation,
        relevant_experience=relevant_experience,
        model_concerns=model_concerns,
        validation_concerns=validation_concerns,
        input_hash=input_hash,
    )
    session.commit()
    session.refresh(row)
    return match_to_dict(row)


def _loads_list(value: str | None) -> list[Any]:
    parsed = _loads(value, [])
    return parsed if isinstance(parsed, list) else []


def _loads_dict(value: str | None) -> dict[str, Any]:
    parsed = _loads(value, {})
    return parsed if isinstance(parsed, dict) else {}


def match_to_dict(row: JobMatch) -> dict[str, Any]:
    job = row.job
    return {
        "job_id": row.job_id,
        "job": {
            "id": job.id,
            "title": job.title,
            "company": job.company,
            "location": job.location,
            "remote": bool(job.remote),
            "workplace_type": job.workplace_type,
            "employment_type": job.employment_type,
            "salary": job.salary,
            "url": job.url,
            "source": job.source,
            "posted_at": job.posted_at.isoformat() if job.posted_at else None,
            "is_open": bool(job.is_open),
        },
        "status": row.status,
        "eligibility": row.eligibility,
        "recommended": bool(row.recommended),
        "score": row.score,
        "rule_score": row.rule_score,
        "model_score": row.model_score,
        "min_score": row.min_score,
        "explanation": row.explanation,
        "reasons": _loads_list(row.reasons_json),
        "required_qualifications": _loads_list(row.required_json),
        "preferred_qualifications": _loads_list(row.preferred_json),
        "confirmed": _loads_list(row.confirmed_json),
        "missing_required": _loads_list(row.missing_required_json),
        "missing_preferred": _loads_list(row.missing_preferred_json),
        "unknown": _loads_list(row.unknown_json),
        "concerns": _loads_list(row.concerns_json),
        "relevant_experience": _loads_list(row.relevant_experience_json),
        "skill_matches": _loads_list(row.skill_matches_json),
        "seniority": _loads_dict(row.seniority_json),
        "model_used": bool(row.model_used),
        "model_error": row.model_error,
        "engine_version": row.engine_version,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def get_match(session: Session, job_id: int) -> dict[str, Any] | None:
    row = session.scalar(select(JobMatch).where(JobMatch.job_id == job_id).limit(1))
    return match_to_dict(row) if row is not None else None


def list_matches(
    session: Session,
    *,
    status: str = "all",
    min_score: int | None = None,
    include_unmatched: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Ranked matches (best first), optionally including jobs with no match."""
    if include_unmatched:
        statement = select(Job, JobMatch).outerjoin(JobMatch, JobMatch.job_id == Job.id)
        conditions = []
        if status and status != "all":
            if status == "unmatched":
                conditions.append(JobMatch.id.is_(None))
            else:
                conditions.append(JobMatch.status == status)
        if min_score is not None:
            conditions.append(func.coalesce(JobMatch.score, -1) >= min_score)
        if conditions:
            statement = statement.where(*conditions)
        total = int(
            session.scalar(
                select(func.count(Job.id)).outerjoin(JobMatch, JobMatch.job_id == Job.id).where(*conditions)
            )
            or 0
        )
        rows = session.execute(
            statement.order_by(
                func.coalesce(JobMatch.score, -1).desc(),
                func.coalesce(Job.posted_at, Job.first_seen_at).desc(),
                Job.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        ).all()
        payload: list[dict[str, Any]] = []
        for job, match in rows:
            if match is None:
                payload.append(
                    {
                        "job_id": job.id,
                        "job": {
                            "id": job.id,
                            "title": job.title,
                            "company": job.company,
                            "location": job.location,
                            "remote": bool(job.remote),
                            "workplace_type": job.workplace_type,
                            "employment_type": job.employment_type,
                            "salary": job.salary,
                            "url": job.url,
                            "source": job.source,
                            "posted_at": job.posted_at.isoformat() if job.posted_at else None,
                            "is_open": bool(job.is_open),
                        },
                        "status": "unmatched",
                        "eligibility": "unknown",
                        "recommended": False,
                        "score": None,
                        "rule_score": None,
                        "model_score": None,
                        "min_score": None,
                        "explanation": "No match has been computed for this job yet.",
                        "reasons": [],
                        "required_qualifications": [],
                        "preferred_qualifications": [],
                        "confirmed": [],
                        "missing_required": [],
                        "missing_preferred": [],
                        "unknown": [],
                        "concerns": [],
                        "relevant_experience": [],
                        "skill_matches": [],
                        "seniority": {},
                        "model_used": False,
                        "model_error": "",
                        "engine_version": "",
                        "created_at": None,
                        "updated_at": None,
                    }
                )
            else:
                payload.append(match_to_dict(match))
        return payload, total

    statement = select(JobMatch).join(Job, JobMatch.job_id == Job.id)
    conditions = []
    if status and status != "all":
        conditions.append(JobMatch.status == status)
    if min_score is not None:
        conditions.append(JobMatch.score >= min_score)
    if conditions:
        statement = statement.where(*conditions)
    total = int(
        session.scalar(
            select(func.count(JobMatch.id)).join(Job, JobMatch.job_id == Job.id).where(*conditions)
        )
        or 0
    )
    rows = session.scalars(
        statement.order_by(
            JobMatch.score.desc(),
            func.coalesce(Job.posted_at, Job.first_seen_at).desc(),
            JobMatch.id.desc(),
        )
        .limit(limit)
        .offset(offset)
    ).all()
    return [match_to_dict(row) for row in rows], total


def run_matches(
    session: Session,
    settings: Settings,
    *,
    limit: int = 25,
    force: bool = False,
    use_model: bool = True,
) -> dict[str, Any]:
    """Compute matches for the newest open jobs, isolating per-job failures."""
    prefs = get_preferences(session)
    jobs = session.scalars(
        select(Job)
        .where(Job.is_open.is_(True))
        .order_by(func.coalesce(Job.posted_at, Job.first_seen_at).desc(), Job.id.desc())
        .limit(limit)
    ).all()
    matches: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for job in jobs:
        try:
            matches.append(
                compute_match(
                    session, job, settings, prefs=prefs, use_model=use_model, force=force
                )
            )
        except MatchModelInvalid as exc:
            errors.append(
                {
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company,
                    "error": str(exc),
                }
            )
    return {
        "matches": matches,
        "errors": errors,
        "requested": len(jobs),
        "computed": len(matches),
        "error_count": len(errors),
    }
