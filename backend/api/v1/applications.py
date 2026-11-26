"""One-click application API routes.

The flow is deliberately explicit: start a fill, poll the report, then review
the visible browser and submit by hand.  No endpoint submits an application.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.api.deps import get_db
from backend.services.application_service import (
    ApplicationError,
    ApplicationLaunchError,
    DuplicateApplicationError,
    ProfileIncompleteError,
    attempt_to_dict,
    get_attempt,
    list_attempts,
    request_close,
    start_application,
)


router = APIRouter(prefix="/applications", tags=["One-click applications"])
screenshots_router = APIRouter(tags=["One-click applications"])


class StartApplicationRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    job_url: str
    job_title: str = ""
    company: str = ""
    source: str = ""


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Fill an application from the profile and stop before submission",
)
def start(
    payload: StartApplicationRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    settings = request.app.state.settings
    try:
        attempt = start_application(
            db,
            settings,
            job_url=payload.job_url,
            job_title=payload.job_title,
            company=payload.company,
            source=payload.source,
        )
    except ProfileIncompleteError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": str(exc), "missing": exc.missing},
        )
    except DuplicateApplicationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"message": str(exc), "attempt_id": exc.attempt_id},
        )
    except ApplicationLaunchError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    except ApplicationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return attempt_to_dict(attempt)


@router.get("", summary="List recent one-click attempts")
def list_all(limit: int = 25, db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"attempts": [attempt_to_dict(item) for item in list_attempts(db, limit)]}


@router.get("/{attempt_id}", summary="Read one attempt report")
def get_one(attempt_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    attempt = get_attempt(db, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found")
    return attempt_to_dict(attempt)


@router.post("/{attempt_id}/close", summary="Ask the review browser to close")
def close(attempt_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    attempt = request_close(db, attempt_id)
    if attempt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attempt not found")
    return attempt_to_dict(attempt)
