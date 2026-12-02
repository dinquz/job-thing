"""Local applicant profile and screening answers.

Everything in this module stays on the local machine.  The profile is the
single source of truth for the one-click application filler; screening answers
are only usable when the user has explicitly approved them.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.models import (
    ApplicantProfile,
    Candidate,
    Resume,
    ScreeningAnswer,
)

PROFILE_ID = 1

# Fields the user can edit on the profile page.  Keeping this list explicit
# stops arbitrary JSON keys from becoming ORM attributes.
PROFILE_TEXT_FIELDS: tuple[str, ...] = (
    "first_name",
    "last_name",
    "full_name",
    "email",
    "phone",
    "address_line1",
    "address_line2",
    "city",
    "state",
    "postal_code",
    "country",
    "linkedin_url",
    "github_url",
    "portfolio_url",
    "current_title",
    "current_company",
    "highest_degree",
    "field_of_study",
    "university",
    "skills",
    "professional_summary",
    "cover_letter",
    "desired_salary",
    "work_preference",
    "available_start_date",
)

PROFILE_INT_FIELDS: tuple[str, ...] = ("graduation_year",)
PROFILE_FLOAT_FIELDS: tuple[str, ...] = ("years_experience",)
PROFILE_BOOL_FIELDS: tuple[str, ...] = ("willing_to_relocate",)

# Common screening questions.  ``sensitive`` means the filler will not use an
# answer unless it has been approved.  Custom keys are allowed, but these are
# the ones shown in the profile UI and recognised by the field mapper.
SCREENING_QUESTIONS: tuple[dict[str, str], ...] = (
    {
        "key": "work_authorization",
        "question": "Are you legally authorized to work in the United States?",
        "hint": "For example: Yes — US citizen, Yes — green card, No — requires sponsorship.",
    },
    {
        "key": "sponsorship_required",
        "question": "Will you now or in the future require visa sponsorship?",
        "hint": "Yes or No.",
    },
    {
        "key": "criminal_history",
        "question": "Have you ever been convicted of a felony?",
        "hint": "Yes or No. This is a legal declaration; approve it explicitly.",
    },
    {
        "key": "disability_status",
        "question": "Disability status",
        "hint": "For example: No disability, or Yes — I have a disability.",
    },
    {
        "key": "veteran_status",
        "question": "Veteran status",
        "hint": "For example: I am not a protected veteran.",
    },
    {
        "key": "gender",
        "question": "Gender",
        "hint": "Optional demographic question.",
    },
    {
        "key": "race_ethnicity",
        "question": "Race / ethnicity",
        "hint": "Optional demographic question.",
    },
    {
        "key": "age_group",
        "question": "Age group",
        "hint": "Optional demographic question.",
    },
    {
        "key": "citizenship",
        "question": "Citizenship status",
        "hint": "For example: US citizen, permanent resident, visa holder.",
    },
    {
        "key": "security_clearance",
        "question": "Security clearance",
        "hint": "For example: None, Secret, Top Secret.",
    },
    {
        "key": "work_schedule",
        "question": "Are you comfortable working a compressed 4-day work schedule?",
        "hint": "Yes or No.",
    },
    {
        "key": "previous_employment",
        "question": "Have you previously worked at or consulted for this company?",
        "hint": "Yes or No. Approve only when you are sure.",
    },
    {
        "key": "employment_restrictions",
        "question": "Are you subject to employment agreements or post-employment restrictions?",
        "hint": "Yes or No. This is a legal declaration; approve it explicitly.",
    },
)

SCREENING_KEYS: tuple[str, ...] = tuple(q["key"] for q in SCREENING_QUESTIONS)
SENSITIVE_KEYS: set[str] = set(SCREENING_KEYS)

RESUME_EXTENSIONS = {".pdf", ".doc", ".docx", ".txt", ".md"}
MAX_RESUME_BYTES = 10 * 1024 * 1024

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on"}


def _combine_name(first: str | None, last: str | None) -> str | None:
    parts = [p for p in (first, last) if p]
    return " ".join(parts) if parts else None


def _seed_from_candidate(session: Session) -> dict[str, Any]:
    """Build profile defaults from the newest parsed candidate, if any."""
    candidate = session.scalar(select(Candidate).order_by(Candidate.id.desc()).limit(1))
    if candidate is None:
        return {}

    values: dict[str, Any] = {
        "first_name": candidate.first_name,
        "last_name": candidate.last_name,
        "full_name": candidate.full_name or _combine_name(candidate.first_name, candidate.last_name),
        "email": candidate.email,
        "phone": candidate.phone,
        "linkedin_url": candidate.linkedin_url,
        "github_url": candidate.github_url,
        "city": candidate.location_city,
        "state": candidate.location_state,
        "country": candidate.location_country,
        "professional_summary": candidate.professional_summary,
        "skills": candidate.skills,
        "current_title": candidate.current_role,
        "current_company": candidate.current_company,
        "years_experience": _as_float(candidate.total_experience_years),
        "highest_degree": candidate.highest_degree,
        "field_of_study": candidate.field_of_study,
        "university": candidate.university,
        "resume_id": candidate.resume_id,
    }
    return {key: value for key, value in values.items() if value not in (None, "")}


def get_or_create_profile(session: Session) -> tuple[ApplicantProfile, bool]:
    """Return the single profile row, seeding it from the resume once."""
    profile = session.get(ApplicantProfile, PROFILE_ID)
    if profile is not None:
        return profile, False

    seeded = _seed_from_candidate(session)
    profile = ApplicantProfile(id=PROFILE_ID, seeded_from_resume=bool(seeded))
    for key, value in seeded.items():
        if hasattr(profile, key):
            setattr(profile, key, value)

    # Prefer an explicit resume link, then the newest uploaded resume.
    if not profile.resume_id:
        newest = session.scalar(select(Resume).order_by(Resume.id.desc()).limit(1))
        if newest is not None:
            profile.resume_id = newest.id

    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile, bool(seeded)


def get_resume(session: Session, profile: ApplicantProfile) -> Resume | None:
    """Return the resume selected on the profile, or the newest upload."""
    if profile.resume_id:
        resume = session.get(Resume, profile.resume_id)
        if resume is not None:
            return resume
    return session.scalar(select(Resume).order_by(Resume.id.desc()).limit(1))


def resolve_resume_path(session: Session, profile: ApplicantProfile) -> Path | None:
    resume = get_resume(session, profile)
    if resume is None:
        return None
    path = Path(resume.file_path)
    return path if path.is_file() else None


def list_resumes(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(select(Resume).order_by(Resume.id.desc())).all()
    return [
        {
            "id": row.id,
            "filename": row.filename,
            "uploaded_at": row.uploaded_at.isoformat() if row.uploaded_at else None,
            "size_bytes": row.file_size,
            "mime_type": row.mime_type,
        }
        for row in rows
    ]


def _screening_rows(session: Session) -> dict[str, ScreeningAnswer]:
    rows = session.scalars(select(ScreeningAnswer)).all()
    return {row.key: row for row in rows}


def _screening_payload(session: Session) -> dict[str, dict[str, Any]]:
    stored = _screening_rows(session)
    payload: dict[str, dict[str, Any]] = {}
    for question in SCREENING_QUESTIONS:
        row = stored.get(question["key"])
        payload[question["key"]] = {
            "question": (row.question if row and row.question else question["question"]),
            "answer": row.answer if row else "",
            "approved": bool(row.approved) if row else False,
            "hint": question["hint"],
        }
    # Preserve any custom answers the user added.
    known = set(payload)
    for key, row in stored.items():
        if key in known:
            continue
        payload[key] = {
            "question": row.question,
            "answer": row.answer,
            "approved": bool(row.approved),
            "hint": "",
        }
    return payload


def get_approved_answers(session: Session) -> dict[str, str]:
    """Answers the filler is allowed to use, keyed by screening key."""
    rows = session.scalars(select(ScreeningAnswer)).all()
    return {
        row.key: row.answer.strip()
        for row in rows
        if row.approved and row.answer and row.answer.strip()
    }


def profile_to_dict(profile: ApplicantProfile) -> dict[str, Any]:
    payload: dict[str, Any] = {"id": profile.id}
    for field in PROFILE_TEXT_FIELDS:
        payload[field] = getattr(profile, field)
    # SQLite returns Numeric columns as Decimal; JSON and the browser filler
    # both expect plain numbers.
    for field in PROFILE_INT_FIELDS:
        value = getattr(profile, field)
        payload[field] = int(value) if value is not None else None
    for field in PROFILE_FLOAT_FIELDS:
        value = getattr(profile, field)
        payload[field] = float(value) if value is not None else None
    for field in PROFILE_BOOL_FIELDS:
        payload[field] = bool(getattr(profile, field))
    payload["resume_id"] = profile.resume_id
    payload["seeded_from_resume"] = bool(profile.seeded_from_resume)
    payload["created_at"] = profile.created_at.isoformat() if profile.created_at else None
    payload["updated_at"] = profile.updated_at.isoformat() if profile.updated_at else None
    return payload


def missing_for_apply(session: Session, profile: ApplicantProfile) -> list[str]:
    """Human-readable list of fields needed before one-click filling."""
    missing: list[str] = []
    if not (profile.full_name or (profile.first_name and profile.last_name)):
        missing.append("Full name")
    if not profile.email:
        missing.append("Email")
    if not profile.phone:
        missing.append("Phone")
    if resolve_resume_path(session, profile) is None:
        missing.append("Resume file")
    return missing


def profile_payload(session: Session) -> dict[str, Any]:
    profile, _ = get_or_create_profile(session)
    resume = get_resume(session, profile)
    return {
        "profile": profile_to_dict(profile),
        "screening_answers": _screening_payload(session),
        "screening_questions": [dict(q) for q in SCREENING_QUESTIONS],
        "available_resumes": list_resumes(session),
        "resume": (
            {
                "id": resume.id,
                "filename": resume.filename,
                "uploaded_at": resume.uploaded_at.isoformat() if resume.uploaded_at else None,
                "exists": Path(resume.file_path).is_file(),
            }
            if resume is not None
            else None
        ),
        "missing_for_apply": missing_for_apply(session, profile),
    }


def _apply_profile_fields(profile: ApplicantProfile, data: dict[str, Any]) -> None:
    for field in PROFILE_TEXT_FIELDS:
        if field in data:
            value = _clean(data[field])
            if field == "email" and value and not _EMAIL_RE.match(value):
                raise ValueError("Email address is not valid")
            if field in {"linkedin_url", "github_url", "portfolio_url"} and value:
                if not re.match(r"^https?://", value, re.IGNORECASE):
                    value = f"https://{value}"
            setattr(profile, field, value)

    for field in PROFILE_INT_FIELDS:
        if field in data:
            setattr(profile, field, _as_int(data[field]))
    for field in PROFILE_FLOAT_FIELDS:
        if field in data:
            setattr(profile, field, _as_float(data[field]))
    for field in PROFILE_BOOL_FIELDS:
        if field in data:
            setattr(profile, field, _as_bool(data[field]))

    # Keep full_name coherent when it is blank but a first/last name exists.
    if not profile.full_name and ("first_name" in data or "last_name" in data):
        combined = _combine_name(profile.first_name, profile.last_name)
        if combined:
            profile.full_name = combined


def save_profile(session: Session, data: dict[str, Any]) -> dict[str, Any]:
    """Upsert the profile and its screening answers."""
    profile, _ = get_or_create_profile(session)

    _apply_profile_fields(profile, data)

    if "resume_id" in data:
        raw_resume_id = data.get("resume_id")
        if raw_resume_id in (None, ""):
            profile.resume_id = None
        else:
            resume_id = _as_int(raw_resume_id)
            if resume_id is None or session.get(Resume, resume_id) is None:
                raise ValueError("Selected resume does not exist")
            profile.resume_id = resume_id

    answers = data.get("screening_answers")
    if isinstance(answers, dict):
        stored = _screening_rows(session)
        for key, value in answers.items():
            if not isinstance(value, dict):
                continue
            clean_key = str(key).strip()
            if not clean_key:
                continue
            row = stored.get(clean_key)
            if row is None:
                row = ScreeningAnswer(key=clean_key)
                session.add(row)
                stored[clean_key] = row
            answer = _clean(value.get("answer")) or ""
            question = _clean(value.get("question")) or ""
            known = next((q for q in SCREENING_QUESTIONS if q["key"] == clean_key), None)
            row.question = question or (known["question"] if known else clean_key)
            row.answer = answer
            row.approved = bool(value.get("approved")) and bool(answer)
            row.updated_at = utcnow()

    profile.seeded_from_resume = False
    profile.updated_at = utcnow()
    session.commit()
    session.refresh(profile)
    return profile_payload(session)


def save_resume(
    session: Session,
    settings: Settings,
    filename: str,
    content: bytes,
    mime_type: str | None = None,
) -> Resume:
    """Store a resume upload and attach it to the profile."""
    safe_name = Path(filename or "resume.pdf").name
    extension = Path(safe_name).suffix.lower()
    if extension not in RESUME_EXTENSIONS:
        raise ValueError(
            "Resume must be a PDF, DOC, DOCX, TXT, or MD file"
        )
    if not content:
        raise ValueError("Uploaded resume is empty")
    if len(content) > MAX_RESUME_BYTES:
        raise ValueError("Resume is larger than 10 MB")

    settings.ensure_directories()
    stem = Path(safe_name).stem[:80] or "resume"
    unique = uuid.uuid4().hex[:12]
    destination = settings.resolved_data_dir / "uploads" / f"{stem}_{unique}{extension}"
    destination.write_bytes(content)

    resume = Resume(
        filename=safe_name,
        file_path=str(destination),
        mime_type=mime_type or _mime_for(extension),
        file_size=len(content),
        content_hash=hashlib.sha256(content).hexdigest(),
        uploaded_at=utcnow(),
    )
    session.add(resume)
    session.flush()

    profile, _ = get_or_create_profile(session)
    profile.resume_id = resume.id
    profile.updated_at = utcnow()
    session.commit()
    session.refresh(resume)
    return resume


def _mime_for(extension: str) -> str:
    return {
        ".pdf": "application/pdf",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".txt": "text/plain",
        ".md": "text/markdown",
    }.get(extension, "application/octet-stream")


def profile_snapshot(session: Session) -> dict[str, Any]:
    """The plain dict the filler consumes.  Never includes DB objects."""
    profile, _ = get_or_create_profile(session)
    snapshot = profile_to_dict(profile)
    snapshot["approved_answers"] = get_approved_answers(session)
    resume_path = resolve_resume_path(session, profile)
    snapshot["resume_path"] = str(resume_path) if resume_path else None
    return snapshot


def iter_profile_labels(data: dict[str, Any]) -> Iterable[tuple[str, Any]]:
    """Small helper for tests/debugging without exposing the whole row."""
    for field in PROFILE_TEXT_FIELDS + PROFILE_INT_FIELDS + PROFILE_FLOAT_FIELDS + PROFILE_BOOL_FIELDS:
        yield field, data.get(field)
