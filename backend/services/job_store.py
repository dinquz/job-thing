"""Normalized, deduplicated job storage for Milestone 2.

Every import path (feed scrape, manual URL, local JSON, ATS sync) ends in the
same ``jobs`` table.  Identity is the source's stable job id when it exists,
with a normalized URL as the fallback.  Updates never erase a known value with
an empty one, and every run records its errors so an empty list is explainable.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from backend.database.models import Job, JobDiscoveryError, JobDiscoveryRun
from backend.providers.ats.base import slugify
from backend.providers.importing import (
    ImportIssue,
    fingerprint_for,
    normalize_url,
)
from backend.providers.job_sources import JobPosting


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class StoreStats:
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    issues: list[ImportIssue] = field(default_factory=list)

    @property
    def stored(self) -> int:
        return self.new + self.updated


def _posting_payload(posting: JobPosting) -> dict[str, Any]:
    return {
        "source": posting.source,
        "title": posting.title,
        "company": posting.company,
        "url": posting.url,
        "location": posting.location,
        "remote": posting.remote,
        "posted_at": posting.posted_at.isoformat() if posting.posted_at else None,
        "date_kind": posting.date_kind,
        "description": posting.description,
        "tags": list(posting.tags),
        "salary_min": posting.salary_min,
        "salary_max": posting.salary_max,
        "salary_text": posting.salary_text,
        "job_id": posting.job_id,
        "employment_type": posting.employment_type,
        "workplace_type": posting.workplace_type,
        "date_label": posting.date_label,
        "date_precision": posting.date_precision,
        "department": posting.department,
        "required_qualifications": posting.required_qualifications,
        "preferred_qualifications": posting.preferred_qualifications,
    }


def _salary_text(posting: JobPosting) -> str:
    if posting.salary_text and posting.salary_text.strip():
        return posting.salary_text.strip()[:1000]
    if posting.salary_min is None and posting.salary_max is None:
        return ""
    span = f"{posting.salary_min or ''}-{posting.salary_max or ''}".strip("-")
    return span[:1000]


def _same_datetime(current: datetime | None, new: datetime | None) -> bool:
    if current is None or new is None:
        return current is None and new is None
    try:
        return current.replace(tzinfo=None) == new.replace(tzinfo=None)
    except (TypeError, ValueError):
        return current == new


def _set_if_changed(row: Job, field: str, value: Any, changed: list[str]) -> None:
    current = getattr(row, field)
    if isinstance(value, datetime) or isinstance(current, datetime):
        same = _same_datetime(current, value)
    else:
        same = current == value
    if not same:
        setattr(row, field, value)
        changed.append(field)


def upsert_posting(
    session: Session,
    posting: JobPosting,
    *,
    now: datetime | None = None,
) -> tuple[str, Job]:
    """Insert or update one posting; return ``(status, row)``."""
    now = now or utcnow()
    title = (posting.title or "").strip()
    company = (posting.company or "").strip()
    if not title or not company:
        raise ValueError("A job needs both a company and a title")

    source = (posting.source or "unknown").strip()
    company_slug = slugify(company)
    url_key = normalize_url(posting.url)
    job_id = (posting.job_id or "").strip()
    fingerprint = fingerprint_for(source, company_slug, job_id, url_key)
    if not fingerprint:
        raise ValueError("A job needs a stable id or a valid URL")

    row = session.scalar(select(Job).where(Job.fingerprint == fingerprint).limit(1))
    if row is None and url_key:
        row = session.scalar(select(Job).where(Job.url_key == url_key).limit(1))

    values: dict[str, Any] = {
        "title": title,
        "company": company,
        "company_slug": company_slug,
        "ats": source,
        "ats_job_id": job_id or fingerprint,
        "location": posting.location or "",
        "remote": bool(posting.remote),
        "department": posting.department or "",
        "employment_type": posting.employment_type or "",
        "posted_at": posting.posted_at,
        "url": posting.url or "",
        "url_key": url_key,
        "apply_url": posting.url or "",
        "description_text": posting.description or "",
        "salary": _salary_text(posting),
        "required_qualifications": posting.required_qualifications or "",
        "preferred_qualifications": posting.preferred_qualifications or "",
        "date_kind": posting.date_kind or "posted",
        "workplace_type": posting.workplace_type or "",
        "source": source,
        "raw_json": json.dumps(_posting_payload(posting), ensure_ascii=False),
        "last_seen_at": now,
        "fetched_at": now,
    }

    if row is None:
        row = Job(
            fingerprint=fingerprint,
            first_seen_at=now,
            is_open=True,
            **values,
        )
        session.add(row)
        session.flush()
        return "new", row

    changed: list[str] = []
    for field_name, value in values.items():
        # Do not replace a known value with an empty one (except the explicit
        # boolean/date fields above, which are always meaningful).
        if value in ("", None) and getattr(row, field_name) not in ("", None):
            continue
        _set_if_changed(row, field_name, value, changed)
    if not row.is_open:
        row.is_open = True
        row.closed_at = None
        changed.append("is_open")
    session.flush()
    return ("updated" if changed else "unchanged"), row


def store_postings(
    session: Session,
    postings: list[JobPosting],
    *,
    source: str,
    now: datetime | None = None,
) -> StoreStats:
    """Store a batch, isolating bad rows and de-duplicating within the batch."""
    stats = StoreStats()
    seen: set[str] = set()
    now = now or utcnow()
    for posting in postings:
        if not posting.source:
            posting.source = source
        company_slug = slugify(posting.company or "")
        fingerprint = fingerprint_for(
            posting.source or source,
            company_slug,
            (posting.job_id or "").strip(),
            normalize_url(posting.url),
        )
        if fingerprint and fingerprint in seen:
            stats.unchanged += 1
            continue
        if fingerprint:
            seen.add(fingerprint)
        try:
            status, _row = upsert_posting(session, posting, now=now)
        except ValueError as exc:
            stats.skipped += 1
            stats.issues.append(
                ImportIssue(
                    source,
                    posting.url or posting.title,
                    "invalid_posting",
                    str(exc),
                )
            )
            continue
        if status == "new":
            stats.new += 1
        elif status == "updated":
            stats.updated += 1
        else:
            stats.unchanged += 1
    return stats


def job_to_dict(row: Job) -> dict[str, Any]:
    return {
        "id": row.id,
        "fingerprint": row.fingerprint,
        "company": row.company,
        "company_slug": row.company_slug,
        "title": row.title,
        "location": row.location,
        "remote": row.remote,
        "workplace_type": row.workplace_type,
        "department": row.department,
        "employment_type": row.employment_type,
        "salary": row.salary,
        "description": row.description_text,
        "required_qualifications": row.required_qualifications,
        "preferred_qualifications": row.preferred_qualifications,
        "url": row.url,
        "apply_url": row.apply_url,
        "source": row.source,
        "ats": row.ats,
        "ats_job_id": row.ats_job_id,
        "date_kind": row.date_kind,
        "posted_at": row.posted_at.isoformat() if row.posted_at else None,
        "first_seen_at": row.first_seen_at.isoformat() if row.first_seen_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "is_open": row.is_open,
        "raw": row.raw,
    }


def _conditions(
    *,
    q: str | None,
    company: str | None,
    location: str | None,
    employment_type: str | None,
    remote: bool | None,
    source: str | None,
    status: str,
) -> list[Any]:
    conditions: list[Any] = []
    if status == "open":
        conditions.append(Job.is_open.is_(True))
    elif status == "closed":
        conditions.append(Job.is_open.is_(False))
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(
            or_(
                Job.title.ilike(pattern),
                Job.company.ilike(pattern),
                Job.description_text.ilike(pattern),
            )
        )
    if company:
        conditions.append(Job.company.ilike(f"%{company.strip()}%"))
    if location:
        conditions.append(Job.location.ilike(f"%{location.strip()}%"))
    if employment_type:
        conditions.append(Job.employment_type.ilike(f"%{employment_type.strip()}%"))
    if remote is not None:
        conditions.append(Job.remote.is_(remote))
    if source:
        conditions.append(Job.source.ilike(f"%{source.strip()}%"))
    return conditions


def list_jobs(
    session: Session,
    *,
    q: str | None = None,
    company: str | None = None,
    location: str | None = None,
    employment_type: str | None = None,
    remote: bool | None = None,
    source: str | None = None,
    status: str = "open",
    sort: str = "newest",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Job], int]:
    conditions = _conditions(
        q=q,
        company=company,
        location=location,
        employment_type=employment_type,
        remote=remote,
        source=source,
        status=status,
    )
    total = int(session.scalar(select(func.count(Job.id)).where(*conditions)) or 0)
    query = select(Job).where(*conditions)
    if sort == "oldest":
        query = query.order_by(func.coalesce(Job.posted_at, Job.first_seen_at).asc())
    elif sort == "company":
        query = query.order_by(Job.company.asc(), Job.title.asc())
    elif sort == "title":
        query = query.order_by(Job.title.asc(), Job.company.asc())
    else:
        query = query.order_by(func.coalesce(Job.posted_at, Job.first_seen_at).desc())
    rows = list(session.scalars(query.limit(limit).offset(offset)).all())
    return rows, total


def get_job(session: Session, job_id: int) -> Job | None:
    return session.get(Job, job_id)


# --------------------------------------------------------------------------
# Discovery logs
# --------------------------------------------------------------------------


def start_run(
    session: Session,
    *,
    kind: str,
    source: str = "",
    details: dict[str, Any] | None = None,
) -> JobDiscoveryRun:
    run = JobDiscoveryRun(
        kind=kind,
        source=source,
        status="running",
        started_at=utcnow(),
        details_json=json.dumps(details or {}, ensure_ascii=False),
    )
    session.add(run)
    session.flush()
    return run


def finish_run(
    session: Session,
    run: JobDiscoveryRun,
    *,
    fetched: int,
    stats: StoreStats | None = None,
    issues: list[ImportIssue] | None = None,
    status: str | None = None,
    message: str = "",
) -> None:
    issues = issues or []
    stats = stats or StoreStats()
    run.fetched = fetched
    run.stored_new = stats.new
    run.stored_updated = stats.updated
    run.duplicates = stats.unchanged + stats.skipped
    run.error_count = len(issues)
    run.status = status or ("partial" if issues else "ok")
    run.message = message
    run.finished_at = utcnow()
    for issue in issues:
        run.errors.append(
            JobDiscoveryError(
                source=issue.source,
                target=issue.target,
                error_type=issue.error_type,
                message=issue.message,
            )
        )
    session.flush()


def run_to_dict(run: JobDiscoveryRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "kind": run.kind,
        "source": run.source,
        "status": run.status,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "fetched": run.fetched,
        "stored_new": run.stored_new,
        "stored_updated": run.stored_updated,
        "duplicates": run.duplicates,
        "error_count": run.error_count,
        "message": run.message,
        "errors": [
            {
                "source": error.source,
                "target": error.target,
                "error_type": error.error_type,
                "message": error.message,
            }
            for error in run.errors
        ],
    }


def list_runs(session: Session, limit: int = 20) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(JobDiscoveryRun)
        .order_by(JobDiscoveryRun.started_at.desc(), JobDiscoveryRun.id.desc())
        .limit(limit)
    ).all()
    return [run_to_dict(row) for row in rows]
