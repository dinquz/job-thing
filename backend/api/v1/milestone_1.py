"""API routes for Milestone 1: Resume ingestion and candidate profiles.

These endpoints are the thin Milestone-1 surface.  The full flow (suggestions,
conflicts, facts, screening answers) lives under ``/api/v1/profile``; both go
through the same ingestion service so there is exactly one parsing path.
"""

from __future__ import annotations

from typing import Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from pydantic import BaseModel, ConfigDict, EmailStr, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.database.models import Candidate, Resume
from backend.services.resume_ingest import (
    DuplicateResumeError,
    ResumeIngestError,
    ingest_resume,
)


router = APIRouter(prefix="/milestone-1", tags=["Milestone 1: Resume Ingestion"])


class ResumeUploadRequest(BaseModel):
    """Request model for resume upload."""

    filename: Optional[str] = None

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        # Check for path traversal attempts
        if ".." in v or v.startswith("/"):
            raise ValueError("Invalid filename")
        return v


class ResumeUploadResponse(BaseModel):
    """Response model for resume upload."""

    resume_id: int
    candidate_id: Optional[int] = None
    message: str


class CandidateProfileResponse(BaseModel):
    """Response model for candidate profile retrieval."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    full_name: Optional[str] = None
    email: Optional[EmailStr | None] = None
    phone: Optional[str] = None
    linkedin_url: Optional[str] = None
    github_url: Optional[str] = None
    location_city: Optional[str] = None
    professional_summary: Optional[str] = None
    skills: Optional[str] = None


class CandidateProfileCreateRequest(BaseModel):
    """Request model for creating a candidate profile."""

    resume_id: int


@router.post(
    "/resume/upload",
    response_model=ResumeUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a resume file and create candidate profile",
    description=(
        "Uploads a resume file (PDF, DOCX, TXT, or MD), extracts structured data "
        "and records it as unverified facts. Nothing is written to the applicant "
        "profile until the user confirms it."
    ),
)
async def upload_resume(
    request: Request,
    file: UploadFile = File(..., description="Resume file to upload"),
    filename: str | None = Form(None),
    db: Session = Depends(get_db),
) -> ResumeUploadResponse:
    """Upload a resume and record the extracted candidate data."""
    settings = request.app.state.settings
    content = await file.read()
    try:
        result = ingest_resume(
            db,
            settings,
            filename or file.filename or "resume.pdf",
            content,
            file.content_type,
        )
    except DuplicateResumeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ResumeIngestError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )

    if result.status == "parse_failed":
        message = "Resume stored, but no text could be read: " + "; ".join(
            result.warnings
        )
    else:
        message = (
            f"Resume stored and {len(result.fields)} field(s) extracted. "
            "Review and verify them on the profile page."
        )
    return ResumeUploadResponse(
        resume_id=result.resume.id,
        candidate_id=result.candidate.id if result.candidate else None,
        message=message,
    )


@router.get(
    "/candidate/{candidate_id}",
    response_model=CandidateProfileResponse,
    summary="Get candidate profile by ID",
    description="Retrieves a verified candidate profile by their unique ID.",
)
def get_candidate_profile(
    candidate_id: int, db: Session = Depends(get_db)
) -> Candidate:
    """Retrieve a candidate profile by ID."""
    candidate = db.get(Candidate, candidate_id)
    if candidate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Candidate with ID {candidate_id} not found",
        )
    return candidate


@router.get(
    "/resume/{resume_id}",
    response_model=ResumeUploadResponse,
    summary="Get resume details by ID",
    description="Retrieves a resume file record by its unique ID.",
)
def get_resume(resume_id: int, db: Session = Depends(get_db)) -> ResumeUploadResponse:
    """Retrieve a resume record by ID."""
    resume = db.get(Resume, resume_id)
    if resume is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Resume with ID {resume_id} not found",
        )
    candidate = db.scalar(select(Candidate).where(Candidate.resume_id == resume.id))
    return ResumeUploadResponse(
        resume_id=resume.id,
        candidate_id=candidate.id if candidate else None,
        message="Resume retrieved successfully",
    )


@router.get(
    "/stats/candidates",
    summary="Get candidate statistics",
    description="Returns basic statistics about the number of candidates and resumes.",
)
def get_candidate_stats(db: Session = Depends(get_db)) -> dict[str, int]:
    """Get statistics about candidates and resumes."""
    total_candidates = db.scalar(select(func.count(Candidate.id))) or 0
    linked_resumes = db.scalar(select(func.count(Resume.id))) or 0
    return {
        "total_candidates": int(total_candidates),
        "resumes_with_candidates": int(linked_resumes),
    }
