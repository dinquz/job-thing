"""Job scraping and CSV export service.

Jobbie-style discovery, local-first:

1. Build a search profile from the most recent verified candidate
   profile (skills + current role) parsed from the uploaded resume.
2. Pull postings from public job APIs.
3. Keep only postings published within the age window (default: no
   older than 72 hours, with no minimum age). Postings without a
   usable date are counted and skipped, never guessed.
4. Score postings against the profile with an absolute, explainable
   rubric so match percentages are consistent across runs.
5. Exclude management/seniority tracks and non-US postings.
6. De-duplicate against the seen-jobs registry and write a CSV named
   ``jobs_YYYY-MM-DD_Xroles.csv`` under ``data/exports/``.

No application is ever submitted here; this is discovery only.
"""

from __future__ import annotations

import csv
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from backend.database.models import Candidate
from backend.providers.job_sources import JobPosting, JobSource, default_sources
from backend.services.geo import is_us_based

logger = logging.getLogger(__name__)

CSV_COLUMNS = [
    "Date Posted",
    "Match Percentage",
    "Job Title",
    "Company",
    "Location",
    "Remote Status",
    "Employment Type",
    "Salary",
    "Matched Skills",
    "Match Explanation",
    "Job ID",
    "Source",
    "Application URL",
]

# Words ignored when deriving search keywords from a role title.
_STOPWORDS = {
    "the", "and", "for", "with", "a", "an", "of", "at", "in", "on", "to",
    "senior", "junior", "lead", "sr", "jr",
}

# Short tokens that are legitimate search keywords despite their length.
_SHORT_KEYWORD_ALLOWLIST = {"go", "r", "c++", "c#"}

# Resume-sourced tokens so generic they match almost every posting.
_GENERIC_TOKENS = {"english", "study", "workflows", "tools", "research"}

# Career areas recognized in a candidate's professional summary when no
# current role title exists (e.g. students). These are search terms only;
# they are never written back as candidate facts.
_ROLE_PHRASES = (
    "threat intelligence",
    "adversary tracking",
    "cybersecurity",
    "cyber security",
    "information security",
    "penetration testing",
    "offensive security",
    "security analyst",
    "soc analyst",
    "security engineer",
    "security consultant",
    "software engineer",
    "software developer",
    "data analyst",
    "devops",
    "cloud engineer",
    "red team",
    "blue team",
)

# Related terms recruiters actually use, keyed by resume keywords. These
# widen recall for the candidate's domain without fabricating anything:
# they are search terms only. Applied when building the profile.
_KEYWORD_EXPANSIONS = {
    "cybersecurity": ["security", "cyber", "infosec"],
    "cyber security": ["security", "cyber", "infosec"],
    "information security": ["security", "infosec"],
    "security analyst": ["soc", "incident response"],
    "security engineer": ["appsec", "devsecops", "cloud security"],
    "threat intelligence": ["threat intel", "threat hunting", "cyber threat"],
    "penetration testing": ["pentest", "penetration tester", "red team"],
    "offensive security": ["exploitation", "red team"],
    "reverse engineering": ["malware analysis", "binary analysis", "reversing"],
    "reconnaissance": ["osint"],
    "burp suite": ["burp"],
    "linux": ["unix"],
    "x86-64 assembly": ["assembly"],
}

# Target role families for the matching rubric. A posting whose title
# signals one of these (or a "security" + engineer/researcher/analyst
# combination) is role-aligned for a security-track resume.
_ROLE_CATEGORY_PHRASES = (
    "security engineer",
    "product security",
    "cloud security",
    "application security",
    "appsec",
    "security research",
    "detection engineer",
    "detection and response",
    "detection & response",
    "threat intelligence",
    "threat intel",
    "threat research",
    "vulnerability research",
    "vulnerability management",
    "offensive security",
    "red team",
    "infrastructure security",
    "devsecops",
    "security automation",
    "incident response",
    "information security",
    "security analyst",
    "soc analyst",
    "soc engineer",
    "cyber defense",
    "cyber defence",
    "adversary",
    "malware",
    "security consultant",
    "penetration tester",
    "penetration testing",
    "security operations",
    "security team",
    "security organization",
    "security org",
    "trust and safety",
    "privacy engineering",
)

# Title role-match fallback: "security" paired with a practitioner noun.
_ROLE_NOUNS = ("engineer", "researcher", "analyst", "consultant", "architect")

# Title words that mark roles the candidate does not want (seniority
# tracks). Matched on word boundaries. Standard Engineer I/II/III,
# Security Engineer, and Senior Security Engineer roles stay eligible.
_DEFAULT_TITLE_EXCLUDES = (
    "manager",
    "director",
    "head of",
    "vp",
    "vice president",
    "staff",
    "principal",
    "distinguished",
    "chief",
    "ciso",
    "cto",
    "ceo",
)

# How many core skills form the denominator of the skill-alignment
# component. Keeps percentages meaningful for keyword-rich resumes.
_CORE_SKILL_CAP = 10


def _sanitize_keywords(values: list[str]) -> list[str]:
    """Lowercase, strip qualifiers, drop noise tokens, de-duplicate."""
    cleaned: list[str] = []
    for value in values:
        token = re.sub(r"\([^)]*\)", "", value).strip().lower()  # drop "(fluent)" etc.
        token = re.sub(r"\s+", " ", token)
        if not token or token in _STOPWORDS or token in _GENERIC_TOKENS:
            continue
        if len(token) < 3 and token not in _SHORT_KEYWORD_ALLOWLIST:
            continue
        if token.startswith("and ") or token.startswith("or "):
            continue
        cleaned.append(token)
    return list(dict.fromkeys(cleaned))


def _expand_keywords(keywords: list[str]) -> list[str]:
    """Append related recruiter-vocabulary terms for known keywords."""
    expanded: list[str] = []
    for keyword in keywords:
        expanded.append(keyword)
        expanded.extend(_KEYWORD_EXPANSIONS.get(keyword, []))
    return list(dict.fromkeys(expanded))


@dataclass
class SearchProfile:
    """Keywords derived from the candidate's resume."""

    role_keywords: list[str] = field(default_factory=list)
    skill_keywords: list[str] = field(default_factory=list)

    @property
    def all_keywords(self) -> list[str]:
        return list(dict.fromkeys(self.role_keywords + self.skill_keywords))

    @property
    def core_skills(self) -> list[str]:
        """Skills scored for skill-alignment (capped for stable math)."""
        skills = [k for k in self.skill_keywords if k not in self.role_keywords]
        return skills[:_CORE_SKILL_CAP]

    @property
    def is_empty(self) -> bool:
        return not self.all_keywords


@dataclass
class ScrapeResult:
    """Outcome of one scrape run."""

    csv_path: Path
    total_fetched: int = 0
    skipped_no_date: int = 0
    too_young: int = 0
    too_old: int = 0
    duplicates: int = 0
    already_seen: int = 0
    not_remote: int = 0
    not_us: int = 0
    seniority_excluded: int = 0
    below_match: int = 0
    matched: int = 0
    per_source: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    # All normalized postings fetched by the sources, before age/match
    # filtering.  The API persists these into the M2 job store; the CSV still
    # contains only ranked matches.
    postings: list[JobPosting] = field(default_factory=list)
    ran_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def build_search_profile(db: Session, extra_keywords: list[str] | None = None) -> SearchProfile:
    """Derive search keywords from the newest candidate profile.

    Sources, in order: the candidate's current role title, their skills
    string, verified skill facts, and (for candidates without a role
    title, such as students) career phrases from the professional
    summary. Falls back to only the caller-supplied keywords when no
    candidate exists yet.
    """
    profile = SearchProfile()
    candidate = db.query(Candidate).order_by(Candidate.id.desc()).first()
    if candidate is not None:
        if candidate.current_role:
            profile.role_keywords = _sanitize_keywords(
                re.split(r"[\s/,\-]+", candidate.current_role.lower())
            )
        if candidate.skills:
            profile.skill_keywords = _sanitize_keywords(
                re.split(r"[;,|\n]+", candidate.skills)
            )

        # Verified skill facts add anything the flat string missed.
        skill_facts = [
            fact.fact_value
            for fact in candidate.verified_facts
            if fact.fact_type == "skill" and fact.fact_value
        ]
        if skill_facts:
            profile.skill_keywords = _sanitize_keywords(
                profile.skill_keywords + skill_facts
            )

        # No role title on file (e.g. students, career changers): derive
        # role keywords from career phrases in the professional summary.
        if not profile.role_keywords and candidate.professional_summary:
            summary_lower = candidate.professional_summary.lower()
            profile.role_keywords = [
                phrase for phrase in _ROLE_PHRASES if phrase in summary_lower
            ]
    if extra_keywords:
        profile.role_keywords = _sanitize_keywords(
            profile.role_keywords + list(extra_keywords)
        )
    # Expand last so every keyword (resume-derived or caller-supplied)
    # gains its related recruiter-vocabulary terms.
    profile.role_keywords = _expand_keywords(profile.role_keywords)
    profile.skill_keywords = _expand_keywords(profile.skill_keywords)
    return profile


def _normalized_title(title: str) -> str:
    text = title.lower().replace("&", " and ")
    return re.sub(r"\s+", " ", text).strip()


def _title_role_aligned(title: str) -> bool:
    """True when the posting title signals a target security role."""
    normalized = _normalized_title(title)
    if any(phrase in normalized for phrase in _ROLE_CATEGORY_PHRASES):
        return True
    return "security" in normalized and any(noun in normalized for noun in _ROLE_NOUNS)


def _description_role_aligned(description: str) -> bool:
    text = _normalized_title(description[:4000])
    return any(phrase in text for phrase in _ROLE_CATEGORY_PHRASES)


def compute_match(
    posting: JobPosting, profile: SearchProfile
) -> tuple[int, list[str], str]:
    """Absolute, explainable match score (0-100) against the resume.

    Rubric (identical across runs — depends only on posting + profile):
      - Title confirms a target security role: starts at 60 (meaningful
        alignment by definition for this resume's track) plus up to 40
        from skill alignment.
      - Description indicates a security role but the title does not:
        skill alignment only, capped at 30 — a non-security title can
        never cross 60, no matter how many skills it names.
      - Neither: 0.

    Skill alignment = share of the profile's core skills (capped at 10)
    found in the title/tags/description. Returns
    ``(percent, matched_keywords, explanation)``.
    """
    matched: list[str] = []
    if profile.is_empty:
        return 0, [], "No candidate profile on file"

    title = posting.title.lower()
    tags_lower = " ".join(posting.tags).lower()
    haystack = f"{title} {tags_lower} {posting.description[:4000]}".lower()

    for keyword in profile.all_keywords:
        if keyword in title or keyword in tags_lower or keyword in haystack:
            matched.append(keyword)

    core = profile.core_skills
    core_matched = [s for s in core if s in title or s in tags_lower or s in haystack]
    skill_fraction = (len(core_matched) / len(core)) if core else 0.0

    role_title = _title_role_aligned(posting.title)
    role_desc = (not role_title) and _description_role_aligned(posting.description)
    if role_title:
        percent = 60 + round(skill_fraction * 40)
    elif role_desc:
        percent = round(skill_fraction * 30)
    else:
        percent = 0
    percent = min(100, percent)

    parts = []
    if role_title:
        parts.append("title matches target security role")
    elif role_desc:
        parts.append("description indicates a target security role")
    else:
        parts.append("title is not a target security role")
    if core:
        parts.append(
            f"{len(core_matched)}/{len(core)} core skills: "
            + (", ".join(core_matched[:8]) if core_matched else "none found")
        )
    explanation = "; ".join(parts)
    return percent, matched, explanation


def _normalize_url(url: str) -> str:
    """Normalize a posting URL into a stable identity for de-duplication.

    Strips query strings (tracking params) and fragments, lowercases
    scheme/host, so the same listing seen on Monday and Tuesday maps to
    the same key.
    """
    url = (url or "").strip().lower()
    if not url:
        return ""
    url = re.sub(r"^https?://", "", url)
    url = url.split("#", 1)[0].split("?", 1)[0]
    return url.rstrip("/")


def _identity_key(posting: JobPosting) -> str:
    """Stable identity: source job ID when present, else canonical URL.

    The source is part of the key because some ID schemes (Workday's
    ``JR-12345``) are only unique within one company's tenant.
    """
    if posting.job_id:
        return f"id:{posting.source}:{posting.job_id.strip().lower()}"
    return f"url:{_normalize_url(posting.url)}"


class SeenStore:
    """Persistent registry of listings already exported.

    Kept as JSON next to the CSVs. Used to guarantee that consecutive
    runs (e.g. Monday's and Tuesday's CSVs) contain no overlapping
    listings. Entries older than ``prune_days`` are forgotten so a job
    genuinely re-posted a month later is treated as new again.
    """

    def __init__(self, path: Path, prune_days: int = 30) -> None:
        self.path = Path(path)
        self.prune_days = prune_days
        self._seen: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._seen = {str(k): str(v) for k, v in data.items()}
        except (json.JSONDecodeError, OSError):
            self._seen = {}  # corrupted file: start over
        # Legacy entries (pre-job-id format) stored bare normalized URLs;
        # re-key them so exported-before is still honored across the
        # format change.
        migrated = {}
        for key, value in self._seen.items():
            if key.startswith("id:") or key.startswith("url:"):
                migrated[key] = value
            else:
                migrated[f"url:{key}"] = value
        self._seen = migrated

    def contains_posting(self, posting: JobPosting) -> bool:
        return _identity_key(posting) in self._seen

    def mark(self, postings: list[JobPosting], when: datetime | None = None) -> None:
        """Record exported postings as seen and prune stale entries."""
        when = when or datetime.now(timezone.utc)
        for posting in postings:
            self._seen[_identity_key(posting)] = when.date().isoformat()
        # Prune relative to wall-clock now, not to the marked date.
        cutoff = (datetime.now(timezone.utc) - timedelta(days=self.prune_days)).date().isoformat()
        self._seen = {k: v for k, v in self._seen.items() if v >= cutoff}
        self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._seen, indent=0), encoding="utf-8")

    def __len__(self) -> int:
        return len(self._seen)


def _is_remote(posting: JobPosting) -> bool:
    """Whether a posting is remote, per its own structured data or text.

    The source's structured ``workplaceType`` is authoritative when it
    says Hybrid (several boards set a loose remote flag on hybrid roles),
    then the source's explicit remote flag, then the posting's own
    location/title text (some sources, like Greenhouse, do not expose a
    structured remote field but do write "Remote" in the location).
    """
    workplace = (posting.workplace_type or "").lower()
    if workplace == "hybrid":
        return False
    if posting.remote or workplace == "remote":
        return True
    text = f"{posting.location} {posting.title}".lower()
    return "remote" in text


def _remote_status(posting: JobPosting) -> str:
    """Human-readable remote status for the CSV."""
    workplace = (posting.workplace_type or "").lower()
    text = f"{posting.location} {posting.title}".lower()
    if workplace == "hybrid" or "hybrid" in text:
        return "Hybrid"
    if _is_remote(posting):
        return "Remote"
    return "On-site"


def filter_and_rank(
    postings: list[JobPosting],
    profile: SearchProfile,
    min_age_hours: float = 0.0,
    max_age_hours: float = 72.0,
    now: datetime | None = None,
    location_contains: str | None = None,
    min_match_percent: int = 60,
    seen_store: SeenStore | None = None,
    remote_only: bool = False,
    us_only: bool = True,
    exclude_title_words: set[str] | None = None,
) -> tuple[list[tuple[JobPosting, int, list[str], str]], dict[str, int]]:
    """Filter to the age window, classify geography, score, and rank.

    Returns ranked ``(posting, percent, matched, explanation)`` tuples
    sorted by match percentage descending, plus skip counters.
    Postings with no parsed date are excluded by design: we never claim
    an age we cannot prove.
    """
    now = now or datetime.now(timezone.utc)
    min_age_hours = max(min_age_hours, 0.0)
    max_age_hours = max(max_age_hours, min_age_hours)
    young_cutoff = now - timedelta(hours=min_age_hours)
    old_cutoff = now - timedelta(hours=max_age_hours)
    location_needle = (location_contains or "").strip().lower()
    exclude_words = {w.lower() for w in (exclude_title_words or _DEFAULT_TITLE_EXCLUDES)}
    stats = {
        "fetched": len(postings),
        "no_date": 0,
        "too_young": 0,
        "too_old": 0,
        "duplicates": 0,
        "already_seen": 0,
        "not_remote": 0,
        "not_us": 0,
        "seniority_excluded": 0,
        "below_match": 0,
    }
    seen_this_run: set[str] = set()
    scored: list[tuple[JobPosting, int, list[str], str]] = []

    for posting in postings:
        if posting.posted_at is None:
            stats["no_date"] += 1
            continue
        if posting.posted_at > now + timedelta(minutes=5):
            # Clock skew in a source's feed; treat as "just posted".
            posting.posted_at = now
        if posting.posted_at > young_cutoff:
            stats["too_young"] += 1  # newer than the window's minimum age
            continue
        if posting.posted_at < old_cutoff:
            stats["too_old"] += 1
            continue
        if not posting.title or not posting.url:
            continue
        if any(
            re.search(rf"\b{re.escape(word)}\b", posting.title, re.IGNORECASE)
            for word in exclude_words
        ):
            stats["seniority_excluded"] += 1
            continue
        if remote_only and not _is_remote(posting):
            stats["not_remote"] += 1
            continue
        if us_only and not is_us_based(posting.location, _is_remote(posting), posting.title):
            stats["not_us"] += 1
            continue
        if location_needle and not _is_remote(posting) and location_needle not in posting.location.lower():
            stats["location_mismatch"] = stats.get("location_mismatch", 0) + 1
            continue
        if seen_store is not None and seen_store.contains_posting(posting):
            stats["already_seen"] += 1
            continue
        key = _identity_key(posting)
        if key in seen_this_run:
            stats["duplicates"] += 1
            continue
        seen_this_run.add(key)
        percent, matched, explanation = compute_match(posting, profile)
        if not profile.is_empty and percent < min_match_percent:
            stats["below_match"] += 1
            continue
        scored.append((posting, percent, matched, explanation))

    scored.sort(key=lambda item: (item[1], item[0].posted_at or now), reverse=True)
    return scored, stats


def _csv_path_for(output_dir: Path, role_count: int, now: datetime) -> Path:
    """``jobs_2026-11-17_12roles.csv``; same-day reruns get a time suffix."""
    base = f"jobs_{now.strftime('%Y-%m-%d')}_{role_count}roles"
    path = output_dir / f"{base}.csv"
    if not path.exists():
        return path
    return output_dir / f"{base}_{now.strftime('%H%M%S')}.csv"


def _format_salary(posting: JobPosting) -> str:
    if posting.salary_min and posting.salary_max:
        return f"{posting.salary_min:,.0f}-{posting.salary_max:,.0f}"
    if posting.salary_min:
        return f"{posting.salary_min:,.0f}+"
    if posting.salary_max:
        return f"up to {posting.salary_max:,.0f}"
    return ""


def write_csv(
    ranked: list[tuple[JobPosting, int, list[str], str]],
    output_dir: Path,
    now: datetime | None = None,
) -> Path:
    """Write the qualifying postings to the date + role-count CSV.

    The file is always created, even with zero rows. ``utf-8-sig``
    keeps Excel happy; HTTPS URLs render clickable in Excel.
    """
    now = now or datetime.now(timezone.utc)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = _csv_path_for(output_dir, len(ranked), now)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_COLUMNS)
        for posting, percent, matched, explanation in ranked:
            writer.writerow([
                posting.posted_at.strftime("%Y-%m-%d %H:%M UTC") if posting.posted_at else "",
                percent,
                posting.title,
                posting.company,
                posting.location,
                _remote_status(posting),
                posting.employment_type,
                _format_salary(posting),
                ";".join(matched),
                explanation,
                posting.job_id,
                posting.source,
                posting.url if posting.url.startswith("http") else f"https://{posting.url}",
            ])
    return path


def run_scrape(
    profile: SearchProfile,
    min_age_hours: float = 0.0,
    max_age_hours: float = 72.0,
    output_dir: Path | None = None,
    sources: list[JobSource] | None = None,
    limit_per_source: int = 100,
    location_contains: str | None = None,
    min_match_percent: int = 60,
    seen_store: SeenStore | None = None,
    remote_only: bool = False,
    us_only: bool = True,
    exclude_title_words: set[str] | None = None,
    now: datetime | None = None,
) -> ScrapeResult:
    """Fetch, filter, score, and export. Never raises for one bad source.

    ``now`` pins the evaluation clock (age windows, CSV filename,
    ``ran_at``); tests pass their frozen ``NOW`` so date-window assertions
    cannot silently drift as wall-clock time moves past fixture dates.
    """
    sources = sources or default_sources()
    output_dir = output_dir or Path("data/exports")
    now = now or datetime.now(timezone.utc)
    result = ScrapeResult(csv_path=output_dir / "pending.csv", ran_at=now)

    all_postings: list[JobPosting] = []
    for source in sources:
        try:
            fetched = source.fetch(limit=limit_per_source)
            result.per_source[source.name] = len(fetched)
            all_postings.extend(fetched)
        except Exception as exc:  # noqa: BLE001 - one dead source must not kill the run
            logger.warning("Job source %s failed: %s", source.name, exc)
            result.per_source[source.name] = 0
            result.errors.append(f"{source.name}: {exc}")

    result.total_fetched = len(all_postings)
    result.postings = list(all_postings)
    ranked, stats = filter_and_rank(
        all_postings,
        profile,
        min_age_hours=min_age_hours,
        max_age_hours=max_age_hours,
        location_contains=location_contains,
        min_match_percent=min_match_percent,
        seen_store=seen_store,
        remote_only=remote_only,
        us_only=us_only,
        exclude_title_words=exclude_title_words,
        now=now,
    )
    result.skipped_no_date = stats["no_date"]
    result.too_young = stats["too_young"]
    result.too_old = stats["too_old"]
    result.duplicates = stats["duplicates"]
    result.already_seen = stats["already_seen"]
    result.not_remote = stats["not_remote"]
    result.not_us = stats["not_us"]
    result.seniority_excluded = stats["seniority_excluded"]
    result.below_match = stats["below_match"]
    result.matched = len(ranked)

    result.csv_path = write_csv(ranked, output_dir, now=now)

    # Mark only the listings we actually exported as seen. The no-overlap
    # promise is between CSVs, so a posting that scored below the bar
    # today (never in any CSV) can still surface later if it scores.
    if seen_store is not None:
        seen_store.mark([p for p, _, _, _ in ranked])
    return result
