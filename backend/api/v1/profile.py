"""Profile and one-click application API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.services.profile_service import (
    list_resumes,
    profile_payload,
    save_profile,
    save_resume,
)


router = APIRouter(prefix="/profile", tags=["Applicant profile"])


class ScreeningAnswerIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    question: str | None = None
    answer: str | None = None
    approved: bool = False


class ProfilePayload(BaseModel):
    model_config = ConfigDict(extra="ignore")

    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None

    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None

    linkedin_url: str | None = None
    github_url: str | None = None
    portfolio_url: str | None = None

    current_title: str | None = None
    current_company: str | None = None
    years_experience: float | None = None
    highest_degree: str | None = None
    field_of_study: str | None = None
    university: str | None = None
    graduation_year: int | None = None
    skills: str | None = None
    professional_summary: str | None = None
    cover_letter: str | None = None

    desired_salary: str | None = None
    work_preference: str | None = None
    available_start_date: str | None = None
    willing_to_relocate: bool | None = None

    resume_id: int | None = None
    screening_answers: dict[str, ScreeningAnswerIn] | None = None


@router.get("", summary="Read the local applicant profile")
def get_profile(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return the profile, approved answers, resumes, and missing fields."""
    return profile_payload(db)


@router.put("", summary="Save the local applicant profile")
def put_profile(payload: ProfilePayload, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Upsert profile fields and screening answers."""
    data = payload.model_dump(exclude_unset=True)
    try:
        return save_profile(db, data)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


@router.get("/resumes", summary="List uploaded resumes")
def get_resumes(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"resumes": list_resumes(db)}


@router.post(
    "/resume",
    status_code=status.HTTP_201_CREATED,
    summary="Upload a resume and attach it to the profile",
)
async def upload_resume(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    settings = request.app.state.settings
    content = await file.read()
    try:
        resume = save_resume(
            db,
            settings,
            file.filename or "resume.pdf",
            content,
            file.content_type,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))
    return {
        "resume": {
            "id": resume.id,
            "filename": resume.filename,
            "size_bytes": resume.file_size,
        },
        **profile_payload(db),
    }
