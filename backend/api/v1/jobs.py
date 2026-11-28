"""API routes for job discovery (scrape + CSV export)."""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.providers.job_sources import default_sources
from backend.services.job_scraper import SeenStore, build_search_profile, run_scrape


router = APIRouter(prefix="/jobs", tags=["Job Discovery"])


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


@router.post(
    "/scrape",
    response_model=ScrapeResponse,
    summary="Run one job scrape and export a CSV",
    description=(
        "Fetches postings from public job APIs, keeps only those posted within the "
        "age window (default 0-72 hours old) that are US-based, match the candidate "
        "profile at >=60%, and have not been exported before, then writes a CSV "
        "under data/exports/. No application is submitted."
    ),
)
def scrape_jobs(
    payload: ScrapeRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> ScrapeResponse:
    """Run the scraper once and export the CSV."""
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
