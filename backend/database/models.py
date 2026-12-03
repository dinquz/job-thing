"""ORM models for Milestone 0 and Milestone 1.

Milestone 0: Infrastructure tables (SchemaVersion, AppState)
Milestone 1: Candidate and resume models for verified candidate profiles
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text, ForeignKey, Enum as SQLEnum, Numeric, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class SchemaVersion(Base):
    """Tracks the SQLite schema version."""

    __tablename__ = "schema_version"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class AppState(Base):
    """Small key/value store for durable application state.

    Used by Milestone 0 smoke tests to prove that data survives a reconnect.
    Later milestones may add dedicated tables for worker state.
    """

    __tablename__ = "app_state"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Resume(Base):
    """Stores uploaded resume files.

    Milestone 1: Each candidate can have one primary resume file.
    The resume is parsed to extract structured data and create a verified
    candidate profile.
    """

    __tablename__ = "resumes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # File storage
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), nullable=True)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)

    # SHA-256 of the uploaded bytes. Used to detect duplicate uploads without
    # re-parsing them. Nullable for rows created before schema version 2.
    content_hash: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True, index=True
    )

    # Upload metadata
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    # Relationship to candidate (nullable since resume may be parsed later)
    candidate_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("candidates.id"), nullable=True, unique=True
    )
    candidate: Mapped[Optional["Candidate"]] = relationship(
        foreign_keys=[candidate_id], lazy="joined"
    )

    # Relationship to verified facts
    verified_facts: Mapped[list["VerifiedFact"]] = relationship(
        back_populates="resume", lazy="selectin"
    )


class ResumeParsingStatus(Base):
    """Tracks the parsing status of a resume.

    Milestone 1: Used to track when a resume is being parsed and whether
    it has been successfully converted to a candidate profile.
    """

    __tablename__ = "resume_parsing_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    resume_id: Mapped[int] = mapped_column(Integer, ForeignKey("resumes.id"), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending")  # pending, parsing, completed, failed
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parsed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class Candidate(Base):
    """Verified candidate profile.

    Milestone 1: Created from a parsed resume after LLM verification.
    Contains structured, verified information about the candidate.
    """

    __tablename__ = "candidates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Personal information (verified by LLM)
    first_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Contact information (verified by LLM)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, unique=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    linkedin_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    github_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Location (verified by LLM)
    location_city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    location_state: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    location_country: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Professional summary (verified by LLM)
    professional_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Skills (comma-separated string for simplicity in Milestone 1)
    skills: Mapped[Optional[str]] = mapped_column(String(2000), nullable=True)

    # Experience information (verified by LLM)
    total_experience_years: Mapped[Optional[float]] = mapped_column(Numeric(precision=10, scale=2), nullable=True)
    current_role: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    current_company: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Education information (verified by LLM)
    highest_degree: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    field_of_study: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    university: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    # Metadata
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    # Relationship to resume
    resume_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("resumes.id"), nullable=True, unique=True
    )
    resume: Mapped[Optional["Resume"]] = relationship(
        foreign_keys=[resume_id], lazy="joined"
    )

    # Relationship to verified facts
    verified_facts: Mapped[list["VerifiedFact"]] = relationship(
        back_populates="candidate", lazy="selectin"
    )


class VerifiedFact(Base):
    """Verified fact extracted from a resume.

    Milestone 1: Each parsed fact is stored here with its source location
    in the original resume and verification status. Used for explainability
    and audit trails.
    """

    __tablename__ = "verified_facts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Timestamps
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Fact details
    fact_type: Mapped[str] = mapped_column(String(50), nullable=False)  # e.g., "email", "skill", "experience"
    fact_value: Mapped[str] = mapped_column(Text, nullable=False)
    confidence_score: Mapped[float] = mapped_column(Numeric(precision=3, scale=2), nullable=False)  # 0.0 to 1.0

    # Source location in original resume (for explainability)
    page_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    text_span_start: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    text_span_end: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    # Verification metadata. ``verified`` means the user confirmed the value;
    # extraction alone (regex or model) never sets it. ``source`` records where
    # the value came from so the UI can separate parsed facts from typed ones.
    verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="resume_text")
    verified_by_llm: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verification_timestamp: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    llm_response_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Relationship to candidate and resume
    candidate_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("candidates.id"), nullable=True
    )
    candidate: Mapped[Optional["Candidate"]] = relationship(
        back_populates="verified_facts", lazy="joined"
    )
    resume_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("resumes.id"), nullable=True
    )
    resume: Mapped[Optional["Resume"]] = relationship(
        back_populates="verified_facts", lazy="joined"
    )


class ApplicantProfile(Base):
    """The single local applicant profile used for one-click form filling.

    This is deliberately separate from :class:`Candidate`: a candidate is the
    parsed/verified resume record, while this is the editable set of answers
    the user wants reused on application forms.  It is never sent anywhere
    except the local browser filling a form.
    """

    __tablename__ = "applicant_profile"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=1)

    # Identity and contact
    first_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    # Address
    address_line1: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    address_line2: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    state: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    postal_code: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    country: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    # Links
    linkedin_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    github_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    portfolio_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    # Professional
    current_title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    current_company: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    years_experience: Mapped[Optional[float]] = mapped_column(Numeric(4, 1), nullable=True)
    highest_degree: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    field_of_study: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    university: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    graduation_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    skills: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    professional_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cover_letter: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Preferences
    desired_salary: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    work_preference: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    available_start_date: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    willing_to_relocate: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Resume to upload (falls back to the newest uploaded resume)
    resume_id: Mapped[Optional[int]] = mapped_column(ForeignKey("resumes.id"), nullable=True)

    # True when the row was prefilled from the parsed resume and not yet saved
    # by the user.  Purely informational; the UI tells the user to review it.
    seeded_from_resume: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ScreeningAnswer(Base):
    """A user-approved answer to a screening question.

    The browser filler may only use an answer when ``approved`` is true.  An
    unapproved answer is shown to the user as a pending question instead of
    being guessed.
    """

    __tablename__ = "screening_answers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    question: Mapped[str] = mapped_column(Text, nullable=False, default="")
    answer: Mapped[str] = mapped_column(Text, nullable=False, default="")
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ApplicationAttempt(Base):
    """One one-click application attempt.

    Statuses:
      queued / filling       browser helper is working
      awaiting_review        form filled; browser left open for the human
      needs_input            form filled but required/approved answers are missing
      manual_review_required login/CAPTCHA or an unsupported flow was detected
      failed                 the helper could not fill the form
      browser_closed         the human closed the review browser

    There is intentionally no ``submitted`` status: submission is a human
    action performed in the visible browser, not something this app records
    without evidence.
    """

    __tablename__ = "application_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_url: Mapped[str] = mapped_column(Text, nullable=False)
    job_title: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    company: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    source: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued", index=True)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # JSON arrays of human-readable strings / objects
    filled_fields: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    skipped_fields: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    missing_required: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    sensitive_pending: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    sensitive_filled: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    screenshot_path: Mapped[Optional[str]] = mapped_column(String(1000), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    close_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Job(Base):
    """Normalized ATS posting persisted by the ingestion pipeline.

    ``fingerprint`` is ``sha1("{ats}:{company_slug}:{ats_job_id}")`` and is the
    stable upsert key.  Rows are never deleted by sync: a posting missing from
    a successful board fetch is marked ``is_open = 0`` with ``closed_at`` set,
    so closures can be reported honestly.
    """

    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(String(40), nullable=False, unique=True, index=True)

    company: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    company_slug: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    ats: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    ats_job_id: Mapped[str] = mapped_column(String(255), nullable=False)

    title: Mapped[str] = mapped_column(String(500), nullable=False)
    location: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    remote: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    department: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    employment_type: Mapped[str] = mapped_column(String(255), nullable=False, default="")

    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Normalized URL used as the deduplication fallback when a source has no
    # stable job id.  ``url`` keeps the source's original value for display.
    url_key: Mapped[str] = mapped_column(String(2048), nullable=False, default="", index=True)
    apply_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    salary: Mapped[str] = mapped_column(String(1000), nullable=False, default="")

    # Required/preferred qualifications when the source states them.  Empty
    # means "not provided", never "none" — the UI shows it as unknown.
    required_qualifications: Mapped[str] = mapped_column(Text, nullable=False, default="")
    preferred_qualifications: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # "posted" or "updated": what the source's date actually means.
    date_kind: Mapped[str] = mapped_column(String(20), nullable=False, default="posted")
    workplace_type: Mapped[str] = mapped_column(String(50), nullable=False, default="")

    source: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    raw_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    is_open: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    @property
    def raw(self) -> dict:
        """Parsed provider payload (stored as ``raw_json`` text in SQLite)."""
        try:
            value = json.loads(self.raw_json or "{}")
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {"value": value}


class JobDiscoveryRun(Base):
    """One import/discovery run, with per-source error records.

    Runs are written even when every provider fails, so the dashboard can show
    what happened instead of a silently empty job list.
    """

    __tablename__ = "job_discovery_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running", index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    fetched: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stored_new: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stored_updated: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicates: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    details_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    errors: Mapped[list["JobDiscoveryError"]] = relationship(
        back_populates="run", cascade="all, delete-orphan", lazy="selectin"
    )


class JobDiscoveryError(Base):
    """A readable, source-specific failure from one discovery run."""

    __tablename__ = "job_discovery_errors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(
        ForeignKey("job_discovery_runs.id"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    target: Mapped[str] = mapped_column(String(2048), nullable=False, default="")
    error_type: Mapped[str] = mapped_column(String(80), nullable=False, default="")
    message: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    run: Mapped["JobDiscoveryRun"] = relationship(back_populates="errors")


class MatchPreferences(Base):
    """User-adjustable matching thresholds and preferences (M3).

    A single row (``id = 1``) mirrors :class:`ApplicantProfile`.  List fields are
    stored as JSON text so the table stays additive and easy to inspect.
    """

    __tablename__ = "match_preferences"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False, default=1)

    min_score: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    remote_only: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    workplace_types_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    locations_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    employment_types_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    required_keywords_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    excluded_keywords_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    included_companies_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    excluded_companies_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")

    min_salary: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    max_seniority: Mapped[str] = mapped_column(String(30), nullable=False, default="")

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class JobMatch(Base):
    """Cached, explainable match for one job.

    The row is keyed by ``job_id`` and stores the input hash used to build it.
    A profile, preference, or job-content change produces a different hash, so
    the next request recomputes instead of serving a stale explanation.  The
    deterministic eligibility result is stored separately from the model score:
    an ineligible job is always ineligible, no matter what the model says.
    """

    __tablename__ = "job_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id"), nullable=False, unique=True, index=True
    )

    status: Mapped[str] = mapped_column(String(30), nullable=False, default="eligible", index=True)
    eligibility: Mapped[str] = mapped_column(String(20), nullable=False, default="eligible")
    recommended: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)

    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0, index=True)
    rule_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    model_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    min_score: Mapped[int] = mapped_column(Integer, nullable=False, default=60)

    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reasons_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    required_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    preferred_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    confirmed_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    missing_required_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    missing_preferred_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    unknown_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    concerns_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    relevant_experience_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    skill_matches_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    seniority_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")

    model_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    model_response_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    engine_version: Mapped[str] = mapped_column(String(30), nullable=False, default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    job: Mapped["Job"] = relationship(lazy="joined")


# End of models
