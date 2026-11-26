"""API routes for Milestone 1: Resume ingestion and candidate profiles."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, EmailStr, field_validator

from backend.config.settings import get_settings
from backend.database.models import (
    Candidate,
    Resume,
)
from backend.services.resume_parser import parse_and_create_candidate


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
    
    class Config:
        from_attributes = True


class CandidateProfileResponse(BaseModel):
    """Response model for candidate profile retrieval."""
    
    id: int
    full_name: Optional[str]
    email: Optional[EmailStr | None] = None
    phone: Optional[str] = None
    linkedin_url: Optional[str] = None
    github_url: Optional[str] = None
    location_city: Optional[str] = None
    professional_summary: Optional[str] = None
    skills: Optional[str] = None
    
    class Config:
        from_attributes = True


class CandidateProfileCreateRequest(BaseModel):
    """Request model for creating a candidate profile."""
    
    resume_id: int


def utcnow() -> datetime:
    """Timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


@router.post(
    "/resume/upload",
    response_model=ResumeUploadResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a resume file and create candidate profile",
    description="Uploads a resume file (PDF or text), parses it to extract structured data, "
                "and creates a verified candidate profile.",
)
async def upload_resume(
    file: UploadFile = File(..., description="Resume file to upload"),
    filename: str | None = Form(None, description="Optional filename override"),
):
    """Upload a resume and automatically create a candidate profile."""
    settings = get_settings()
    
    # Validate file type
    content_type = file.content_type or ""
    allowed_types = ["application/pdf", "text/plain", "text/markdown"]
    
    if not any(allowed in content_type for allowed in allowed_types):
        raise HTTPException(
            status_code=status.HTTP_406_NOT_ACCEPTABLE,
            detail=f"File type not accepted. Allowed: {', '.join(allowed_types)}",
        )
    
    # Generate unique filename to avoid collisions
    original_filename = filename or Path(file.filename).name if file.filename else f"resume_{uuid.uuid4().hex}"
    safe_filename = Path(original_filename).stem  # Remove extension
    
    # Create unique storage path
    timestamp = utcnow()
    unique_id = uuid.uuid4().hex[:12]
    ext = Path(file.filename).suffix.lower() if file.filename else ".txt"
    
    storage_path = settings.resolved_data_dir / "uploads" / f"{safe_filename}_{unique_id}{ext}"
    
    # Save the uploaded file
    with open(storage_path, "wb") as buffer:
        content = await file.read()
        buffer.write(content)
    
    # Get MIME type from content if not provided
    mime_type = content_type
    if not mime_type and ext == ".pdf":
        mime_type = "application/pdf"
    elif not mime_type and ext in [".txt", ".md"]:
        mime_type = "text/plain"
    
    # Create resume record
    now = utcnow()
    resume = Resume(
        filename=original_filename,
        file_path=str(storage_path),
        mime_type=mime_type,
        file_size=len(content),
        uploaded_at=now,
    )
    
    db_session = settings.get_db()
    try:
        db_session.add(resume)
        db_session.flush()  # Get the ID
        
        # Parse resume and create candidate profile
        candidate = parse_and_create_candidate(resume, db_session)
        
        return ResumeUploadResponse(
            resume_id=resume.id,
            candidate_id=candidate.id,
            message=f"Resume uploaded successfully. Candidate profile created with ID {candidate.id}",
        )
    except Exception as e:
        # Clean up the uploaded file on error
        if storage_path.exists():
            storage_path.unlink()
        
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to process resume: {str(e)}",
        )
    finally:
        db_session.close()


@router.get(
    "/candidate/{candidate_id}",
    response_model=CandidateProfileResponse,
    summary="Get candidate profile by ID",
    description="Retrieves a verified candidate profile by their unique ID.",
)
def get_candidate_profile(candidate_id: int):
    """Retrieve a candidate profile by ID."""
    db_session = get_settings().get_db()
    
    try:
        candidate = db_session.query(Candidate).filter(Candidate.id == candidate_id).first()
        
        if not candidate:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Candidate with ID {candidate_id} not found",
            )
        
        return CandidateProfileResponse(**candidate.__dict__)
    finally:
        db_session.close()


@router.get(
    "/resume/{resume_id}",
    response_model=ResumeUploadResponse,
    summary="Get resume details by ID",
    description="Retrieves a resume file record by its unique ID.",
)
def get_resume(resume_id: int):
    """Retrieve a resume record by ID."""
    db_session = get_settings().get_db()
    
    try:
        resume = db_session.query(Resume).filter(Resume.id == resume_id).first()
        
        if not resume:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Resume with ID {resume_id} not found",
            )
        
        return ResumeUploadResponse(
            resume_id=resume.id,
            candidate_id=candidate.id if (candidate := resume.candidate) else None,
            message="Resume retrieved successfully",
        )
    finally:
        db_session.close()


@router.get(
    "/stats/candidates",
    summary="Get candidate statistics",
    description="Returns basic statistics about the number of candidates and resumes.",
)
def get_candidate_stats():
    """Get statistics about candidates and resumes."""
    db_session = get_settings().get_db()
    
    try:
        total_candidates = db_session.query(Candidate).count()
        
        # Get count of resumes with associated candidates
        from sqlalchemy import func
        
        stats_query = db_session.query(
            Resume.candidate_id,
            func.count(Resume.id).label("resume_count"),
        ).group_by(Resume.candidate_id)
        
        total_resumes_with_candidates = sum(row[1] for row in stats_query.all())
        
        return {
            "total_candidates": total_candidates,
            "resumes_with_candidates": total_resumes_with_candidates,
        }
    finally:
        db_session.close()
