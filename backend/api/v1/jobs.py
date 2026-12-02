"""API routes for job discovery and the normalized job store (M2)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.database.models import Job
from backend.providers.ats.http import AtsHttpClient
from backend.providers.importing import ImportIssue, normalize_url
from backend.providers.job_sources import default_sources
from backend.providers.local_json import LocalJsonProvider
from backend.providers.manual_url import ManualUrlProvider
from backend.services import job_store
from backend.services.job_scraper import SeenStore, build_search_profile, run_scrape


router = APIRouter(prefix="/jobs", tags=["Job Discovery"])

MAX_JSON_BYTES = 5 * 1024 * 1024


class ScrapeRequest(BaseModel):
    """Request to run one scrape cycle."""

    min_age_hours: float = Field(
        default=0.0, ge=0, le=168,
        description="Minimum posting age in hours (0 = include just-posted jobs).",
    )
    max_age_hours: float = Field(
        default=72.0, ge=0, le=720,
        description="Maximum posting age in hours (keep jobs no older than this).",
    )
    keywords: list[str] = Field(
        default_factory=list,
        description="Extra keywords. Used with (or without) the resume-derived profile.",
    )
    min_match_percent: int = Field(
        default=60,
        ge=0,
        le=100,
        description="Keep only jobs scoring at least this absolute match percent against the resume.",
    )
    remote_only: bool = Field(
        default=False,
        description="Keep only remote postings (US-only geo filtering is always applied).",
    )
    location_contains: str = Field(
        default="",
        description="Keep only postings whose location contains this substring (remote postings always pass).",
    )


class ScrapeResponse(BaseModel):
    """Summary of one scrape run, including the full exclusion funnel."""

    csv_path: str
    total_fetched: int
    matched: int
    skipped_no_date: int
    too_young: int
    too_old: int
    duplicates: int
    already_seen: int
    not_remote: int
    not_us: int
    seniority_excluded: int
    below_match: int
    per_source: dict[str, int]
    errors: list[str]
    ran_at: str
    # Milestone 2: the same run also writes normalized rows to SQLite.
    stored_new: int = 0
    stored_updated: int = 0
    run_id: int | None = None


class JobUrlImportRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2000)


class JobImportResponse(BaseModel):
    run: dict
    issues: list[dict[str, str]]
    jobs: list[dict] = Field(default_factory=list)


class JobListResponse(BaseModel):
    jobs: list[dict]
    total: int
    limit: int
    offset: int


def _manual_client(settings) -> AtsHttpClient:
    return AtsHttpClient(
        cache_dir=settings.resolved_ats_cache_dir,
        use_cache=False,
        timeout=settings.ats_timeout_seconds,
        max_retries=settings.ats_max_retries,
        min_interval_seconds=settings.ats_min_interval_seconds,
        user_agent=settings.ats_user_agent,
    )


def _run_issues(batch_issues: list[ImportIssue], stats: job_store.StoreStats) -> list[ImportIssue]:
    return [*batch_issues, *stats.issues]


def _stored_jobs(
    db: Session, postings, limit: int = 20
) -> list[dict]:
    """Return the stored rows for a just-imported batch (bounded for the UI)."""
    jobs: list[dict] = []
    seen: set[int] = set()
    for posting in postings[:limit]:
        row = None
        url_key = normalize_url(posting.url)
        if url_key:
            row = db.scalar(select(Job).where(Job.url_key == url_key).limit(1))
        if row is None and posting.job_id:
            row = db.scalar(
                select(Job).where(Job.ats_job_id == posting.job_id).limit(1)
            )
        if row is not None and row.id not in seen:
            seen.add(row.id)
            jobs.append(job_store.job_to_dict(row))
    return jobs


@router.post(
    "/scrape",
    response_model=ScrapeResponse,
    summary="Run one job scrape, export a CSV, and store normalized rows",
    description=(
        "Fetches postings from public job APIs, keeps only those posted within the "
        "age window (default 0-72 hours old) that are US-based, match the candidate "
        "profile at >=60%, and have not been exported before, then writes a CSV "
        "under data/exports/. All fetched postings are also upserted into the local "
        "job store. No application is submitted."
    ),
)
def scrape_jobs(
    payload: ScrapeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> ScrapeResponse:
    """Run the scraper once, export the CSV, and persist the normalized store."""
    settings = request.app.state.settings
    profile = build_search_profile(db, extra_keywords=payload.keywords)

    output_dir = settings.resolved_data_dir / "exports"
    result = run_scrape(
        profile=profile,
        min_age_hours=payload.min_age_hours,
        max_age_hours=payload.max_age_hours,
        output_dir=output_dir,
        sources=default_sources(
            greenhouse_boards=settings.greenhouse_board_list,
            lever_boards=settings.lever_board_list,
            ashby_boards=settings.ashby_board_list,
            workday_sites=settings.workday_board_list,
        ),
        location_contains=payload.location_contains or None,
        min_match_percent=payload.min_match_percent,
        seen_store=SeenStore(output_dir / "seen_jobs.json"),
        remote_only=payload.remote_only,
        us_only=True,
        exclude_title_words=settings.title_exclude_list,
    )

    run = job_store.start_run(
        db,
        kind="feed_scrape",
        source="default_sources",
        details={"per_source": result.per_source},
    )
    issues = [
        ImportIssue(
            source=(error.split(":", 1)[0] if ":" in error else "source"),
            target="",
            error_type="source_error",
            message=error,
        )
        for error in result.errors
    ]
    stats = job_store.store_postings(
        db, list(getattr(result, "postings", [])), source="feed"
    )
    issues.extend(stats.issues)
    job_store.finish_run(
        db,
        run,
        fetched=result.total_fetched,
        stats=stats,
        issues=issues,
        status="partial" if issues else "ok",
    )
    db.commit()

    return ScrapeResponse(
        csv_path=str(result.csv_path),
        total_fetched=result.total_fetched,
        matched=result.matched,
        skipped_no_date=result.skipped_no_date,
        too_young=result.too_young,
        too_old=result.too_old,
        duplicates=result.duplicates,
        already_seen=result.already_seen,
        not_remote=result.not_remote,
        not_us=result.not_us,
        seniority_excluded=result.seniority_excluded,
        below_match=result.below_match,
        per_source=result.per_source,
        errors=result.errors,
        ran_at=result.ran_at.isoformat(),
        stored_new=stats.new,
        stored_updated=stats.updated,
        run_id=run.id,
    )


@router.post(
    "/import/url",
    response_model=JobImportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Import one job from a public URL",
    description=(
        "Fetches a public job page only when robots.txt allows it, reads its "
        "schema.org JobPosting data, and stores the normalized row. If the page "
        "has no structured data, nothing is guessed."
    ),
)
def import_job_url(
    payload: JobUrlImportRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> JobImportResponse:
    settings = request.app.state.settings
    run = job_store.start_run(
        db, kind="manual_url", source=payload.url, details={"url": payload.url}
    )
    batch = ManualUrlProvider().load(payload.url, _manual_client(settings))
    stats = job_store.store_postings(db, batch.postings, source="manual_url")
    issues = _run_issues(batch.issues, stats)
    job_store.finish_run(
        db,
        run,
        fetched=len(batch.postings),
        stats=stats,
        issues=issues,
        status=batch.status,
        message="" if batch.postings else "Nothing was imported.",
    )
    db.commit()

    if not batch.postings:
        upstream = any(
            issue.error_type not in {"invalid_url", "robots_disallowed", "no_jobposting"}
            for issue in issues
        )
        detail = issues[0].message if issues else "No job data could be imported."
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY if upstream else 422,
            detail=detail,
        )

    return JobImportResponse(
        run=job_store.run_to_dict(run),
        issues=[issue.to_dict() for issue in issues],
        jobs=_stored_jobs(db, batch.postings),
    )


@router.post(
    "/import/json",
    response_model=JobImportResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Import structured job listings from a local JSON file",
    description=(
        "Accepts a JSON list (or an object with a jobs list). Company and title "
        "are required; a URL or stable id is required for de-duplication. Invalid "
        "rows are reported and skipped."
    ),
)
async def import_jobs_json(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> JobImportResponse:
    raw = await file.read()
    if len(raw) > MAX_JSON_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="JSON file is larger than 5 MB",
        )
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="JSON file must be UTF-8 encoded",
        ) from exc

    filename = file.filename or "jobs.json"
    run = job_store.start_run(db, kind="local_json", source=filename)
    batch = LocalJsonProvider().load_text(text, filename)
    stats = job_store.store_postings(db, batch.postings, source="local_json")
    issues = _run_issues(batch.issues, stats)
    job_store.finish_run(
        db,
        run,
        fetched=len(batch.postings),
        stats=stats,
        issues=issues,
        status=batch.status,
        message="" if batch.postings else "No rows were imported.",
    )
    db.commit()

    if not batch.postings:
        detail = issues[0].message if issues else "No valid job rows were found."
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail
        )

    return JobImportResponse(
        run=job_store.run_to_dict(run),
        issues=[issue.to_dict() for issue in issues],
        jobs=_stored_jobs(db, batch.postings),
    )


@router.get(
    "/discovery/runs",
    summary="List recent discovery runs and their errors",
)
def list_discovery_runs(
    db: Session = Depends(get_db),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    return {"runs": job_store.list_runs(db, limit=limit)}


@router.get(
    "",
    response_model=JobListResponse,
    summary="List stored jobs with search and filters",
)
def list_jobs(
    db: Session = Depends(get_db),
    q: str = Query(default="", max_length=200),
    company: str = Query(default="", max_length=200),
    location: str = Query(default="", max_length=200),
    employment_type: str = Query(default="", max_length=100),
    source: str = Query(default="", max_length=200),
    remote: bool | None = Query(default=None),
    status_filter: Literal["open", "closed", "all"] = Query(default="open", alias="status"),
    sort: Literal["newest", "oldest", "company", "title"] = Query(default="newest"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> JobListResponse:
    rows, total = job_store.list_jobs(
        db,
        q=q or None,
        company=company or None,
        location=location or None,
        employment_type=employment_type or None,
        remote=remote,
        source=source or None,
        status=status_filter,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return JobListResponse(
        jobs=[job_store.job_to_dict(row) for row in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/exports",
    summary="List exported CSV files",
)
def list_exports(request: Request) -> dict:
    """List CSV exports saved by previous scrape runs."""
    settings = request.app.state.settings
    exports_dir = settings.resolved_data_dir / "exports"
    files = sorted(exports_dir.glob("jobs_*.csv"), reverse=True)
    return {
        "directory": str(exports_dir),
        "files": [
            {
                "name": path.name,
                "path": str(path),
                "size_bytes": path.stat().st_size,
                "modified_at": datetime.fromtimestamp(
                    path.stat().st_mtime, tz=timezone.utc
                ).isoformat(),
            }
            for path in files
        ],
    }


@router.get(
    "/{job_id}",
    summary="Get one stored job",
)
def get_job(job_id: int, db: Session = Depends(get_db)) -> dict:
    row = job_store.get_job(db, job_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        )
    return {"job": job_store.job_to_dict(row)}
