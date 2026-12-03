"""API routes for the Milestone 3 explainable matching engine."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.services import job_store, matching

router = APIRouter(prefix="/matches", tags=["Job Matching"])


class MatchPreferencesIn(BaseModel):
    """Editable thresholds and hard preferences."""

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


class MatchRunRequest(BaseModel):
    """Request to compute a bounded batch of matches."""

    model_config = ConfigDict(extra="ignore")

    limit: int = Field(default=25, ge=1, le=100)
    force: bool = False
    use_model: bool = True


class MatchListResponse(BaseModel):
    matches: list[dict]
    total: int
    limit: int
    offset: int


@router.get(
    "/preferences",
    summary="Read matching thresholds and hard preferences",
)
def get_preferences(db: Session = Depends(get_db)) -> dict:
    prefs = matching.get_preferences(db)
    return {"preferences": matching.preferences_to_dict(prefs)}


@router.put(
    "/preferences",
    summary="Save matching thresholds and hard preferences",
)
def put_preferences(
    payload: MatchPreferencesIn, db: Session = Depends(get_db)
) -> dict:
    try:
        prefs = matching.save_preferences(db, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    return {"preferences": matching.preferences_to_dict(prefs)}


@router.post(
    "/run",
    summary="Compute matches for the newest open jobs",
    description=(
        "Runs the deterministic eligibility rules and, when a local model is "
        "configured, the validated relevance assessment. Hard failures are "
        "reported separately and are never rescued by a model score."
    ),
)
def run_matches(
    payload: MatchRunRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    settings = request.app.state.settings
    return matching.run_matches(
        db,
        settings,
        limit=payload.limit,
        force=payload.force,
        use_model=payload.use_model,
    )


@router.get(
    "",
    response_model=MatchListResponse,
    summary="List matches ranked by match quality",
)
def list_matches(
    db: Session = Depends(get_db),
    status_filter: Literal[
        "all", "eligible", "below_threshold", "ineligible", "error", "unmatched"
    ] = Query(default="all", alias="status"),
    min_score: int | None = Query(default=None, ge=0, le=100),
    include_unmatched: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MatchListResponse:
    rows, total = matching.list_matches(
        db,
        status=status_filter,
        min_score=min_score,
        include_unmatched=include_unmatched,
        limit=limit,
        offset=offset,
    )
    return MatchListResponse(
        matches=rows, total=total, limit=limit, offset=offset
    )


@router.post(
    "/{job_id}",
    summary="Compute (or reuse) the explainable match for one job",
)
def compute_match(
    job_id: int,
    request: Request,
    db: Session = Depends(get_db),
    force: bool = Query(default=False),
) -> dict:
    job = job_store.get_job(db, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Job not found"
        )
    settings = request.app.state.settings
    try:
        return matching.compute_match(db, job, settings, force=force)
    except matching.MatchModelInvalid as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Local model returned an invalid match assessment: {exc}",
        ) from exc


@router.get(
    "/{job_id}",
    summary="Read the cached match for one job",
)
def get_match(job_id: int, db: Session = Depends(get_db)) -> dict:
    match = matching.get_match(db, job_id)
    if match is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No match has been computed for this job yet",
        )
    return match
