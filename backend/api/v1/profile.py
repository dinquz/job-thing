"""Profile and one-click application API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.database.models import VerifiedFact
from backend.services.profile_service import (
    list_resumes,
    profile_payload,
    save_profile,
    utcnow,
)
from backend.services.resume_ingest import (
    DuplicateResumeError,
    ResumeIngestError,
    ingest_resume,
    list_facts,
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
        result = ingest_resume(
            db,
            settings,
            file.filename or "resume.pdf",
            content,
            file.content_type,
        )
    except DuplicateResumeError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        )
    except ResumeIngestError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        )

    ingestion = result.to_dict()
    return {
        "resume": {
            "id": result.resume.id,
            "filename": result.resume.filename,
            "size_bytes": result.resume.file_size,
            "exists": True,
        },
        "ingestion": ingestion,
        **profile_payload(db),
    }


class FactCreate(BaseModel):
    """A fact the user typed by hand (already trusted)."""

    model_config = ConfigDict(extra="ignore")

    fact_type: str
    fact_value: str
    verified: bool = True


class FactUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    fact_type: str | None = None
    fact_value: str | None = None
    verified: bool | None = None


def _fact_payload(fact: VerifiedFact) -> dict[str, Any]:
    return {
        "id": fact.id,
        "fact_type": fact.fact_type,
        "fact_value": fact.fact_value,
        "confidence_score": float(fact.confidence_score or 0),
        "verified": bool(fact.verified),
        "source": fact.source,
        "verified_by_llm": bool(fact.verified_by_llm),
        "created_at": fact.created_at.isoformat() if fact.created_at else None,
    }


@router.get("/facts", summary="List facts extracted for the current candidate")
def get_facts(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Facts are suggestions until the user verifies them."""
    return {"facts": list_facts(db)}


@router.post(
    "/facts",
    status_code=status.HTTP_201_CREATED,
    summary="Add a fact by hand",
)
def create_fact(payload: FactCreate, db: Session = Depends(get_db)) -> dict[str, Any]:
    fact_type = payload.fact_type.strip()
    fact_value = payload.fact_value.strip()
    if not fact_type or not fact_value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Both a fact type and a value are required",
        )
    fact = VerifiedFact(
        fact_type=fact_type[:50],
        fact_value=fact_value,
        confidence_score=1.0,
        verified=payload.verified,
        source="manual",
        verified_by_llm=False,
        verification_timestamp=utcnow() if payload.verified else None,
    )
    db.add(fact)
    db.commit()
    db.refresh(fact)
    return {"fact": _fact_payload(fact)}


@router.put("/facts/{fact_id}", summary="Edit or verify a fact")
def update_fact(
    fact_id: int, payload: FactUpdate, db: Session = Depends(get_db)
) -> dict[str, Any]:
    fact = db.get(VerifiedFact, fact_id)
    if fact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fact not found")

    if payload.fact_type is not None:
        fact_type = payload.fact_type.strip()
        if not fact_type:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Fact type cannot be empty",
            )
        fact.fact_type = fact_type[:50]
    if payload.fact_value is not None:
        fact_value = payload.fact_value.strip()
        if not fact_value:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Fact value cannot be empty",
            )
        fact.fact_value = fact_value
        if fact.source != "manual":
            fact.source = "edited"
    if payload.verified is not None:
        fact.verified = payload.verified
        fact.verification_timestamp = utcnow() if payload.verified else None
    fact.updated_at = utcnow()
    db.commit()
    db.refresh(fact)
    return {"fact": _fact_payload(fact)}


@router.delete(
    "/facts/{fact_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a fact",
)
def delete_fact(fact_id: int, db: Session = Depends(get_db)) -> None:
    fact = db.get(VerifiedFact, fact_id)
    if fact is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fact not found")
    db.delete(fact)
    db.commit()
