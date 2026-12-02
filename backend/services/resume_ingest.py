"""Resume ingestion for Milestone 1.

Pipeline: store the file -> extract text -> parse deterministically -> optionally
enrich with the configured *local* model -> validate -> persist candidate and
facts.  Nothing here writes to the applicant profile: extracted values are
returned as suggestions plus conflicts, and the user applies them explicitly on
the profile page.

Safety rules enforced here:
- duplicate uploads are detected by content hash and reported, never re-stored;
- values already present on the profile are never silently replaced;
- invalid model output falls back to deterministic parsing with a warning;
- a resume that cannot be read is still stored (the user may have uploaded a
  scan) but is reported as ``parse_failed`` rather than guessed at.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.models import (
    Candidate,
    Resume,
    ResumeParsingStatus,
    VerifiedFact,
)
from backend.schemas.resume import NUMERIC_FIELDS, PROFILE_FIELDS, ResumeExtraction
from backend.services import llm_client
from backend.services.profile_service import (
    get_or_create_profile,
    profile_to_dict,
    save_resume,
    utcnow,
)

RESUME_EXTENSIONS = {".pdf", ".doc", ".docx", ".txt", ".md"}

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}")
_LINKEDIN_RE = re.compile(
    r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/in/[A-Za-z0-9_%.-]+", re.IGNORECASE
)
_GITHUB_RE = re.compile(
    r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.-]+", re.IGNORECASE
)
_YEARS_RE = re.compile(
    r"(\d{1,2}(?:\.\d)?)\+?\s*years?(?:\s+of)?\s+(?:professional\s+)?experience",
    re.IGNORECASE,
)
_US_STATES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID",
    "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS",
    "MO", "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK",
    "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV",
    "WI", "WY", "DC",
}
_SECTION_WORDS = (
    "resume",
    "curriculum vitae",
    "summary",
    "profile",
    "objective",
    "contact",
    "experience",
    "education",
    "skills",
    "projects",
    "certifications",
)
_DEGREE_WORDS = (
    "bachelor",
    "master",
    "phd",
    "ph.d",
    "doctorate",
    "associate",
    "b.s",
    "m.s",
    "b.a",
    "m.a",
    "mba",
    "diploma",
)


# Profile field name -> Candidate column. The profile is the source of truth,
# but the candidate row (used by the Milestone-1 endpoints) should still be
# coherent, and the names differ for historical reasons.
CANDIDATE_FIELD_MAP: dict[str, str] = {
    "city": "location_city",
    "state": "location_state",
    "country": "location_country",
    "current_title": "current_role",
    "years_experience": "total_experience_years",
}


class DuplicateResumeError(Exception):
    """The exact bytes were uploaded before."""

    def __init__(self, resume: Resume) -> None:
        super().__init__(
            f"This resume was already uploaded as {resume.filename!r} "
            f"(id {resume.id}); upload a changed version instead."
        )
        self.resume = resume


class ResumeIngestError(ValueError):
    """The upload cannot be accepted (bad type, empty, too large)."""


@dataclass
class IngestResult:
    resume: Resume
    candidate: Candidate | None
    status: str
    fields: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    llm_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "resume": {
                "id": self.resume.id,
                "filename": self.resume.filename,
                "size_bytes": self.resume.file_size,
                "content_hash": self.resume.content_hash,
                "uploaded_at": (
                    self.resume.uploaded_at.isoformat()
                    if self.resume.uploaded_at
                    else None
                ),
            },
            "candidate_id": self.candidate.id if self.candidate else None,
            "status": self.status,
            "fields": self.fields,
            "conflicts": self.conflicts,
            "warnings": self.warnings,
            "llm_used": self.llm_used,
        }


def hash_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def find_duplicate(session: Session, content_hash: str) -> Resume | None:
    return session.scalar(
        select(Resume).where(Resume.content_hash == content_hash).limit(1)
    )


# --------------------------------------------------------------------------
# Text extraction
# --------------------------------------------------------------------------


def _extract_pdf_text(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise ResumeIngestError(
            "PDF support is not installed; run pip install -e \".[resume]\""
        ) from exc

    try:
        reader = PdfReader(str(path))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:  # noqa: BLE001 - surface a readable error
        raise ResumeIngestError(f"Could not read this PDF: {exc}") from exc

    text = "\n".join(part for part in pages if part.strip())
    if not text.strip():
        raise ResumeIngestError(
            "This PDF has no extractable text (it may be a scan). "
            "Upload a text-based PDF or DOCX."
        )
    return text


def _extract_docx_text(path: Path) -> str:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover - dependency is installed
        raise ResumeIngestError(
            "DOCX support is not installed; run pip install -e \".[resume]\""
        ) from exc

    try:
        document = docx.Document(str(path))
    except Exception as exc:  # noqa: BLE001
        raise ResumeIngestError(f"Could not read this DOCX: {exc}") from exc

    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text for cell in row.cells))
    text = "\n".join(part for part in parts if part.strip())
    if not text.strip():
        raise ResumeIngestError("This DOCX contains no readable text.")
    return text


def _extract_plain_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ResumeIngestError("Could not decode this file as text.")


def extract_text(path: Path, filename: str) -> str:
    """Extract plain text from a stored resume, or raise a readable error."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        return _extract_pdf_text(path)
    if suffix == ".docx":
        return _extract_docx_text(path)
    if suffix == ".doc":
        raise ResumeIngestError(
            "Legacy .doc files are not supported; save the resume as .docx or PDF."
        )
    if suffix in {".txt", ".md"}:
        return _extract_plain_text(path)
    raise ResumeIngestError(
        "Resume must be a PDF, DOCX, TXT, or MD file"
    )


# --------------------------------------------------------------------------
# Deterministic parsing
# --------------------------------------------------------------------------


def _header_lines(text: str, limit: int = 15) -> list[str]:
    return [line.strip() for line in text.splitlines()[:limit] if line.strip()]


def _looks_like_name(line: str) -> bool:
    if not 3 <= len(line) <= 60 or "@" in line or any(ch.isdigit() for ch in line):
        return False
    if any(word in line.lower() for word in _SECTION_WORDS):
        return False
    words = line.split()
    if not 2 <= len(words) <= 4:
        return False
    return all(re.fullmatch(r"[A-Za-z][A-Za-z'.-]*", word) for word in words)


def _extract_name(text: str) -> tuple[str | None, str | None, str | None]:
    for line in _header_lines(text):
        if _looks_like_name(line):
            pretty = line if not line.isupper() else line.title()
            parts = pretty.split()
            return parts[0], " ".join(parts[1:]) or None, pretty
    return None, None, None


def _extract_location(text: str) -> tuple[str | None, str | None, str | None]:
    for line in _header_lines(text, limit=20):
        match = re.search(
            r"\b([A-Z][A-Za-z .'-]{2,30}),\s*([A-Z]{2})\b", line
        )
        if match and match.group(2) in _US_STATES:
            return match.group(1).strip(), match.group(2), "United States"
        match = re.search(r"\b([A-Z][A-Za-z .'-]{2,30}),\s*(United States|USA|US)\b", line)
        if match:
            return match.group(1).strip(), None, "United States"
    return None, None, None


def _extract_summary(text: str) -> str | None:
    match = re.search(
        r"(?:professional\s+)?(?:summary|objective|profile)\s*[:\-]\s*(.+?)(?:\n\s*\n|\Z)",
        text,
        re.IGNORECASE | re.DOTALL,
    )
    if not match:
        match = re.search(
            r"^(?:professional\s+)?(?:summary|objective|profile)\s*$\n+(.+?)(?:\n\s*\n|\Z)",
            text,
            re.IGNORECASE | re.MULTILINE | re.DOTALL,
        )
    if not match:
        return None
    summary = re.sub(r"\s+", " ", match.group(1)).strip()
    return summary[:1500] or None


def _extract_skills(text: str) -> list[str]:
    block: str | None = None
    inline = re.search(
        r"^(?:technical\s+)?skills\s*[:\-]\s*(.+?)(?:\n\s*\n|\Z)",
        text,
        re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    if inline:
        block = inline.group(1)
    else:
        heading = re.search(
            r"^(?:technical\s+)?skills\s*$\n(.*?)(?:\n\s*\n|\Z)",
            text,
            re.IGNORECASE | re.MULTILINE | re.DOTALL,
        )
        if heading:
            block = re.sub(r"[A-Za-z][A-Za-z &/]*:\s*", "", heading.group(1))
    if not block:
        return []
    skills: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"[,;\n•|]+", block):
        skill = " ".join(raw.split()).strip(" -")
        if not 1 < len(skill) <= 40:
            continue
        key = skill.lower()
        if key in seen:
            continue
        seen.add(key)
        skills.append(skill)
    return skills[:25]


def _extract_education(text: str) -> tuple[str | None, str | None, str | None, int | None]:
    degree = field_of_study = university = None
    graduation_year = None

    for line in text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        lower = clean.lower()
        if degree is None and any(word in lower for word in _DEGREE_WORDS):
            degree = clean[:120]
            in_match = re.search(r"\bin\s+([A-Za-z &]{3,60})", clean)
            if in_match:
                field_of_study = in_match.group(1).strip()
        if university is None and re.search(
            r"\b(university|college|institute|polytechnic)\b", lower
        ):
            university = clean[:120]
        if graduation_year is None:
            year_match = re.search(r"\b(19[5-9]\d|20[0-4]\d)\b", clean)
            if year_match and (degree or university):
                graduation_year = int(year_match.group(1))
    return degree, field_of_study, university, graduation_year


def _extract_role(text: str) -> tuple[str | None, str | None]:
    for line in text.splitlines()[:40]:
        match = re.match(r"^\s*(.{3,60}?)\s+(?:at|@)\s+(.{2,60})\s*$", line)
        if match:
            return match.group(1).strip(), match.group(2).strip()
    return None, None


def deterministic_extraction(text: str) -> ResumeExtraction:
    """Regex-only extraction. Conservative by design: unknown stays None."""
    first, last, full = _extract_name(text)
    city, state, country = _extract_location(text)
    degree, field_of_study, university, graduation_year = _extract_education(text)
    title, company = _extract_role(text)

    emails = _EMAIL_RE.findall(text)
    phones = _PHONE_RE.findall(text)
    linkedin = _LINKEDIN_RE.search(text)
    github = _GITHUB_RE.search(text)
    years = _YEARS_RE.search(text)

    return ResumeExtraction(
        first_name=first,
        last_name=last,
        full_name=full,
        email=emails[0] if emails else None,
        phone=phones[0] if phones else None,
        linkedin_url=linkedin.group(0) if linkedin else None,
        github_url=github.group(0) if github else None,
        city=city,
        state=state,
        country=country,
        professional_summary=_extract_summary(text),
        skills=_extract_skills(text),
        current_title=title,
        current_company=company,
        years_experience=years.group(1) if years else None,
        highest_degree=degree,
        field_of_study=field_of_study,
        university=university,
        graduation_year=graduation_year,
    )


# --------------------------------------------------------------------------
# Merge + persist
# --------------------------------------------------------------------------


def _merge(base: ResumeExtraction, extra: ResumeExtraction) -> tuple[ResumeExtraction, set[str]]:
    """Fill empty ``base`` fields from ``extra``; return which came from extra."""
    merged = base.model_dump()
    from_extra: set[str] = set()
    for key, value in extra.model_dump().items():
        if key == "skills":
            continue
        if merged.get(key) in (None, "") and value not in (None, "", []):
            merged[key] = value
            from_extra.add(key)
    if not merged.get("skills") and extra.skills:
        merged["skills"] = list(extra.skills)
        from_extra.add("skills")
    return ResumeExtraction.model_validate(merged), from_extra


def _fact_value(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def _create_facts(
    session: Session,
    candidate: Candidate,
    resume: Resume,
    extraction: ResumeExtraction,
    sources: dict[str, str],
) -> int:
    existing = session.scalars(
        select(VerifiedFact).where(VerifiedFact.candidate_id == candidate.id)
    ).all()
    seen = {(fact.fact_type, fact.fact_value.strip().lower()) for fact in existing}

    created = 0
    for name in PROFILE_FIELDS + NUMERIC_FIELDS:
        value = getattr(extraction, name)
        if value in (None, ""):
            continue
        fact_type = name
        fact_value = _fact_value(value)
        key = (fact_type, fact_value.strip().lower())
        if key in seen:
            continue
        seen.add(key)
        session.add(
            VerifiedFact(
                fact_type=fact_type,
                fact_value=fact_value,
                confidence_score=0.9 if sources.get(name) == "resume_text" else 0.75,
                verified=False,
                source=sources.get(name, "resume_text"),
                verified_by_llm=sources.get(name) == "local_llm",
                candidate_id=candidate.id,
                resume_id=resume.id,
            )
        )
        created += 1

    for skill in extraction.skills:
        key = ("skill", skill.strip().lower())
        if key in seen:
            continue
        seen.add(key)
        session.add(
            VerifiedFact(
                fact_type="skill",
                fact_value=skill,
                confidence_score=0.8 if sources.get("skills") == "resume_text" else 0.7,
                verified=False,
                source=sources.get("skills", "resume_text"),
                verified_by_llm=sources.get("skills") == "local_llm",
                candidate_id=candidate.id,
                resume_id=resume.id,
            )
        )
        created += 1
    return created


def _upsert_candidate(
    session: Session, resume: Resume, extraction: ResumeExtraction
) -> tuple[Candidate, list[dict[str, Any]]]:
    """Update the single canonical candidate without overwriting known values."""
    candidate = session.scalar(select(Candidate).order_by(Candidate.id.desc()).limit(1))
    fields = extraction.as_fields()
    conflicts: list[dict[str, Any]] = []

    if candidate is None:
        candidate = Candidate(resume_id=resume.id)
        for key, value in fields.items():
            column = CANDIDATE_FIELD_MAP.get(key, key)
            if hasattr(candidate, column) and value not in (None, ""):
                setattr(candidate, column, value)
        session.add(candidate)
        session.flush()
        return candidate, conflicts

    for key, value in fields.items():
        if value in (None, ""):
            continue
        column = CANDIDATE_FIELD_MAP.get(key, key)
        if not hasattr(candidate, column):
            continue
        current = getattr(candidate, column)
        if current in (None, ""):
            setattr(candidate, column, value)
        elif str(current).strip().lower() != str(value).strip().lower():
            conflicts.append(
                {"field": key, "existing": str(current), "extracted": str(value)}
            )
    candidate.updated_at = utcnow()
    candidate.resume_id = resume.id
    session.flush()
    return candidate, conflicts


def _profile_conflicts(
    session: Session, extraction: ResumeExtraction
) -> list[dict[str, Any]]:
    profile, _ = get_or_create_profile(session)
    current = profile_to_dict(profile)
    conflicts: list[dict[str, Any]] = []
    for key, value in extraction.as_fields().items():
        if value in (None, ""):
            continue
        existing = current.get(key)
        if existing in (None, ""):
            continue
        if str(existing).strip().lower() != str(value).strip().lower():
            conflicts.append(
                {"field": key, "existing": str(existing), "extracted": str(value)}
            )
    return conflicts


def ingest_resume(
    session: Session,
    settings: Settings,
    filename: str,
    content: bytes,
    mime_type: str | None = None,
) -> IngestResult:
    """Store, parse, and record one resume upload."""
    content_hash = hash_bytes(content)
    duplicate = find_duplicate(session, content_hash)
    if duplicate is not None:
        raise DuplicateResumeError(duplicate)

    # Create the profile *before* the candidate exists.  ``get_or_create_profile``
    # seeds an empty profile from the newest candidate, so doing this later would
    # silently copy extracted values into the profile.
    get_or_create_profile(session)

    resume = save_resume(session, settings, filename, content, mime_type)

    warnings: list[str] = []
    status_row = ResumeParsingStatus(
        resume_id=resume.id, status="parsing", parsed_at=None
    )
    session.add(status_row)

    try:
        text = extract_text(Path(resume.file_path), resume.filename)
    except ResumeIngestError as exc:
        status_row.status = "failed"
        status_row.error_message = str(exc)
        status_row.parsed_at = utcnow()
        session.commit()
        session.refresh(resume)
        return IngestResult(
            resume=resume,
            candidate=None,
            status="parse_failed",
            warnings=[str(exc)],
        )

    extraction = deterministic_extraction(text)
    sources = {name: "resume_text" for name in PROFILE_FIELDS + NUMERIC_FIELDS}
    sources["skills"] = "resume_text"
    llm_used = False

    if settings.llm_configured:
        try:
            model_extraction, _response_id = llm_client.extract_resume(text, settings)
            extraction, from_model = _merge(extraction, model_extraction)
            for name in from_model:
                sources[name] = "local_llm"
            llm_used = True
        except llm_client.LLMError as exc:
            warnings.append(
                f"Local model extraction skipped ({exc}). "
                "Deterministic parsing was used instead."
            )

    if extraction.is_empty():
        warnings.append(
            "No structured fields could be read from this resume. "
            "Add the details manually on the profile page."
        )

    candidate, candidate_conflicts = _upsert_candidate(session, resume, extraction)
    facts_created = _create_facts(session, candidate, resume, extraction, sources)
    profile_conflicts = _profile_conflicts(session, extraction)

    status_row.status = "completed"
    status_row.parsed_at = utcnow()
    session.commit()
    session.refresh(resume)

    fields = [
        {
            "field": name,
            "value": _fact_value(getattr(extraction, name)),
            "source": sources.get(name, "resume_text"),
        }
        for name in PROFILE_FIELDS + NUMERIC_FIELDS
        if getattr(extraction, name) not in (None, "")
    ]
    fields.extend(
        {
            "field": "skill",
            "value": skill,
            "source": sources.get("skills", "resume_text"),
        }
        for skill in extraction.skills
    )

    conflicts: list[dict[str, Any]] = []
    seen_fields: set[str] = set()
    for conflict in profile_conflicts + candidate_conflicts:
        if conflict["field"] in seen_fields:
            continue
        seen_fields.add(conflict["field"])
        conflicts.append(conflict)

    return IngestResult(
        resume=resume,
        candidate=candidate,
        status="parsed" if fields else "partial",
        fields=fields,
        conflicts=conflicts,
        warnings=warnings,
        llm_used=llm_used,
    )


def list_facts(session: Session) -> list[dict[str, Any]]:
    """Facts for the newest candidate, newest first."""
    candidate = session.scalar(select(Candidate).order_by(Candidate.id.desc()).limit(1))
    if candidate is None:
        return []
    rows = session.scalars(
        select(VerifiedFact)
        .where(VerifiedFact.candidate_id == candidate.id)
        .order_by(VerifiedFact.id.desc())
    ).all()
    return [
        {
            "id": row.id,
            "fact_type": row.fact_type,
            "fact_value": row.fact_value,
            "confidence_score": float(row.confidence_score or 0),
            "verified": bool(row.verified),
            "source": row.source,
            "verified_by_llm": bool(row.verified_by_llm),
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
