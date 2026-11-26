"""Detached browser helper for one-click applications.

Run by ``backend.services.application_service.launch_helper``.  It opens a
visible Chromium window, fills the application from the local profile, and
stops.  It never submits and never bypasses a login or CAPTCHA.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config.settings import Settings  # noqa: E402


def _record_failure(settings: Settings, attempt_id: int, exc: BaseException) -> None:
    """Mark an attempt failed if the helper died before writing a report."""
    try:
        from datetime import datetime, timezone

        from backend.database.models import ApplicationAttempt
        from backend.database.session import (
            build_engine,
            build_session_factory,
            init_db,
        )

        engine = build_engine(settings)
        factory = build_session_factory(engine)
        init_db(engine, factory)
        try:
            with factory() as session:
                attempt = session.get(ApplicationAttempt, attempt_id)
                if attempt is not None and attempt.status in {"queued", "filling"}:
                    attempt.status = "failed"
                    attempt.error = str(exc)[:500]
                    attempt.message = (
                        "The browser helper stopped before the form was filled."
                    )
                    attempt.updated_at = datetime.now(timezone.utc)
                    session.commit()
        finally:
            engine.dispose()
    except Exception:  # noqa: BLE001 - never mask the original failure
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fill one application and stop before submit.")
    parser.add_argument("--attempt-id", type=int, required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    settings = Settings(
        _env_file=None,
        data_dir=Path(args.data_dir),
        database_url=args.database_url,
    )
    try:
        from backend.services.browser_autofill import run_application

        run_application(args.attempt_id, settings)
    except Exception as exc:  # noqa: BLE001 - report to the attempt row
        print(f"Apply helper failed: {exc}", file=sys.stderr)
        _record_failure(settings, args.attempt_id, exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
