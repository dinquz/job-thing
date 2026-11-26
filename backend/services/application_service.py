"""One-click application attempts and the visible-browser helper launcher.

The helper runs in its own process so the browser can stay open for human
review after the HTTP request returns.  It fills a form and stops; it never
submits.  There is deliberately no submit action anywhere in this module.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.models import ApplicationAttempt
from backend.services.profile_service import (
    get_or_create_profile,
    missing_for_apply,
    resolve_resume_path,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HELPER_SCRIPT = PROJECT_ROOT / "scripts" / "apply_helper.py"

ACTIVE_STATUSES = {
    "queued",
    "filling",
    "awaiting_review",
    "needs_input",
    "manual_review_required",
}

TERMINAL_STATUSES = {"failed", "browser_closed"}


class ApplicationError(RuntimeError):
    """Base error for the one-click flow."""


class ProfileIncompleteError(ApplicationError):
    def __init__(self, missing: list[str]):
        self.missing = missing
        super().__init__("Profile is missing: " + ", ".join(missing))


class DuplicateApplicationError(ApplicationError):
    def __init__(self, attempt_id: int):
        self.attempt_id = attempt_id
        super().__init__("An application for this role is already open")


class ApplicationLaunchError(ApplicationError):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _loads(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def attempt_to_dict(attempt: ApplicationAttempt) -> dict[str, Any]:
    return {
        "id": attempt.id,
        "job_url": attempt.job_url,
        "job_title": attempt.job_title,
        "company": attempt.company,
        "source": attempt.source,
        "status": attempt.status,
        "message": attempt.message,
        "filled_fields": _loads(attempt.filled_fields, []),
        "skipped_fields": _loads(attempt.skipped_fields, []),
        "missing_required": _loads(attempt.missing_required, []),
        "sensitive_pending": _loads(attempt.sensitive_pending, []),
        "sensitive_filled": _loads(attempt.sensitive_filled, []),
        "screenshot_path": attempt.screenshot_path,
        "screenshot_url": (
            f"/api/screenshots/{Path(attempt.screenshot_path).name}"
            if attempt.screenshot_path
            else None
        ),
        "error": attempt.error,
        "close_requested": bool(attempt.close_requested),
        "created_at": attempt.created_at.isoformat() if attempt.created_at else None,
        "updated_at": attempt.updated_at.isoformat() if attempt.updated_at else None,
    }


def get_attempt(session: Session, attempt_id: int) -> ApplicationAttempt | None:
    return session.get(ApplicationAttempt, attempt_id)


def list_attempts(session: Session, limit: int = 25) -> list[ApplicationAttempt]:
    return list(
        session.scalars(
            select(ApplicationAttempt)
            .order_by(ApplicationAttempt.id.desc())
            .limit(max(1, min(limit, 100)))
        ).all()
    )


def find_active_attempt(session: Session, job_url: str) -> ApplicationAttempt | None:
    return session.scalar(
        select(ApplicationAttempt)
        .where(ApplicationAttempt.job_url == job_url)
        .where(ApplicationAttempt.status.in_(ACTIVE_STATUSES))
        .order_by(ApplicationAttempt.id.desc())
        .limit(1)
    )


def _validate_job_url(job_url: str) -> str:
    url = (job_url or "").strip()
    if not url:
        raise ApplicationError("Job URL is required")
    if re.search(r"\s", url):
        raise ApplicationError("Job URL must not contain spaces")
    if not url.lower().startswith(("http://", "https://")):
        url = f"https://{url}"
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ApplicationError("Job URL is not a valid http(s) URL")
    if parsed.username or parsed.password:
        raise ApplicationError("Job URL must not contain credentials")

    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ApplicationError("Job URL is missing a host name")
    if host != "localhost" and not _is_valid_host(host):
        raise ApplicationError("Job URL host is not valid")
    return url


def _is_valid_host(host: str) -> bool:
    if re.fullmatch(r"(?:\d{1,3}\.){3}\d{1,3}", host):
        return all(0 <= int(part) <= 255 for part in host.split("."))
    return bool(
        re.fullmatch(
            r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
            host,
        )
    )


def launch_helper(attempt_id: int, settings: Settings) -> int:
    """Start the detached browser helper and return its PID.

    The helper writes its own status/report into the attempt row, so this
    function only needs to hand off the attempt id and local DB location.
    """
    if not HELPER_SCRIPT.is_file():
        raise ApplicationLaunchError(f"Apply helper is missing: {HELPER_SCRIPT}")

    log_dir = settings.resolved_data_dir / "applications" / str(attempt_id)
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "helper.log"

    command = [
        sys.executable,
        str(HELPER_SCRIPT),
        "--attempt-id",
        str(attempt_id),
        "--data-dir",
        str(settings.resolved_data_dir),
        "--database-url",
        settings.resolved_database_url,
    ]

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    with open(log_path, "ab") as log_handle:
        process = subprocess.Popen(
            command,
            cwd=str(PROJECT_ROOT),
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
            close_fds=True,
        )
    return process.pid


def _attempt_age_seconds(attempt: ApplicationAttempt) -> float:
    updated = attempt.updated_at
    if updated is None:
        return 0.0
    if updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    return max(0.0, (utcnow() - updated).total_seconds())


def start_application(
    session: Session,
    settings: Settings,
    job_url: str,
    job_title: str = "",
    company: str = "",
    source: str = "",
    launcher: Optional[Callable[[int, Settings], int]] = None,
) -> ApplicationAttempt:
    """Validate the profile, create an attempt, and launch the filler."""
    url = _validate_job_url(job_url)

    profile, _ = get_or_create_profile(session)
    missing = missing_for_apply(session, profile)
    if missing:
        raise ProfileIncompleteError(missing)
    if resolve_resume_path(session, profile) is None:
        raise ProfileIncompleteError(["Resume file"])

    existing = find_active_attempt(session, url)
    if existing is not None:
        if _attempt_age_seconds(existing) <= settings.apply_review_timeout_seconds + 300:
            raise DuplicateApplicationError(existing.id)
        # A crashed helper must not block this posting forever.
        existing.status = "failed"
        existing.error = "The review browser stopped responding."
        existing.message = "The previous attempt timed out; starting a new one."
        existing.updated_at = utcnow()
        session.commit()

    attempt = ApplicationAttempt(
        job_url=url,
        job_title=(job_title or "").strip()[:500] or None,
        company=(company or "").strip()[:255] or None,
        source=(source or "").strip()[:100] or None,
        status="queued",
        message="Starting the local browser…",
    )
    session.add(attempt)
    session.commit()
    session.refresh(attempt)

    try:
        pid = (launcher or launch_helper)(attempt.id, settings)
    except Exception as exc:  # noqa: BLE001 - report, do not leave a zombie row
        attempt.status = "failed"
        attempt.error = str(exc)
        attempt.message = "Could not start the browser helper."
        attempt.updated_at = utcnow()
        session.commit()
        raise ApplicationLaunchError(str(exc)) from exc

    attempt.message = f"Browser helper started (pid {pid})."
    attempt.updated_at = utcnow()
    session.commit()
    session.refresh(attempt)
    return attempt


def request_close(session: Session, attempt_id: int) -> ApplicationAttempt | None:
    attempt = session.get(ApplicationAttempt, attempt_id)
    if attempt is None:
        return None
    attempt.close_requested = True
    attempt.updated_at = utcnow()
    session.commit()
    session.refresh(attempt)
    return attempt


def recent_application_summary(session: Session, limit: int = 5) -> list[dict[str, Any]]:
    return [attempt_to_dict(attempt) for attempt in list_attempts(session, limit)]
