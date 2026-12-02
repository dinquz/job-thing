"""ATS sync service: fetch, normalize, persist, diff, and report.

The pipeline is intentionally boring:

1. Load ``companies.yaml`` and ``filters.yaml``.
2. Fetch each company through its registered ATS provider, isolating failures.
3. Upsert normalized rows by ``fingerprint``.
4. Mark postings missing from a successful fetch as closed.
5. Write per-run JSONL files and a machine-readable run report.

No step guesses a posting, a date, or an endpoint.  A provider that fails is
reported as ``error`` and the run continues.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.models import Job
from backend.database.session import build_engine, build_session_factory, init_db
from backend.providers.ats import CompanyConfig, JobRecord, get_provider
from backend.providers.ats.discovery import discover_for_company
from backend.providers.ats.http import AtsHttpClient
from backend.providers.importing import normalize_url


@dataclass
class Filters:
    """Title/location filters from ``filters.yaml``.

    ``include_titles`` is a list of case-insensitive substrings (or ``re:``
    prefixed regular expressions).  An empty include list means "keep all".
    """

    include_titles: list[str] = field(default_factory=list)
    exclude_titles: list[str] = field(default_factory=list)
    exclude_locations: list[str] = field(default_factory=list)
    remote_only: bool = False
    max_age_days: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Filters":
        data = data or {}
        return cls(
            include_titles=[str(x) for x in data.get("include_titles") or []],
            exclude_titles=[str(x) for x in data.get("exclude_titles") or []],
            exclude_locations=[str(x) for x in data.get("exclude_locations") or []],
            remote_only=bool(data.get("remote_only", False)),
            max_age_days=(
                float(data["max_age_days"]) if data.get("max_age_days") is not None else None
            ),
        )

    @staticmethod
    def _term_matches(text: str, term: str) -> bool:
        term = term.strip()
        if not term:
            return False
        if term.lower().startswith("re:"):
            import re

            try:
                return bool(re.search(term[3:], text, re.IGNORECASE))
            except re.error:
                return False
        return term.lower() in text.lower()

    def matches(self, record: JobRecord, now: datetime | None = None) -> bool:
        title = record.title or ""
        if any(self._term_matches(title, term) for term in self.exclude_titles):
            return False
        if self.include_titles and not any(
            self._term_matches(title, term) for term in self.include_titles
        ):
            return False
        location = record.location or ""
        if any(self._term_matches(location, term) for term in self.exclude_locations):
            return False
        if self.remote_only and not record.remote:
            return False
        if self.max_age_days is not None and record.posted_at is not None:
            cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=self.max_age_days)
            if record.posted_at < cutoff:
                return False
        return True


@dataclass
class CompanySyncResult:
    company: str
    ats: str = ""
    board: str = ""
    status: str = "pending"  # ok / empty / error / skipped
    jobs_total: int = 0
    jobs_matching: int = 0
    new: int = 0
    updated: int = 0
    closed: int = 0
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "company": self.company,
            "ats": self.ats,
            "board": self.board,
            "status": self.status,
            "jobs_total": self.jobs_total,
            "jobs_matching": self.jobs_matching,
            "new": self.new,
            "updated": self.updated,
            "closed": self.closed,
            "notes": self.notes,
        }


def load_companies(path: Path) -> list[CompanyConfig]:
    """Load company rows from YAML (``companies:`` list or bare list)."""
    if not path.exists():
        raise FileNotFoundError(f"companies file not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    rows = data.get("companies", []) if isinstance(data, dict) else data
    companies: list[CompanyConfig] = []
    for row in rows or []:
        if isinstance(row, str):
            row = {"name": row}
        if not isinstance(row, dict) or not row.get("name"):
            continue
        companies.append(CompanyConfig.from_dict(row))
    return companies


def load_filters(path: Path) -> Filters:
    if not path.exists():
        return Filters()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Filters.from_dict(data if isinstance(data, dict) else {})


def _record_payload(record: JobRecord) -> dict[str, Any]:
    payload = record.to_dict()
    payload["is_open"] = True
    return payload


def _row_payload(row: Job) -> dict[str, Any]:
    try:
        raw = json.loads(row.raw_json or "{}")
    except (TypeError, ValueError):
        raw = {}
    return {
        "company": row.company,
        "company_slug": row.company_slug,
        "ats": row.ats,
        "ats_job_id": row.ats_job_id,
        "title": row.title,
        "location": row.location,
        "remote": row.remote,
        "department": row.department,
        "employment_type": row.employment_type,
        "posted_at": row.posted_at.isoformat() if row.posted_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "url": row.url,
        "apply_url": row.apply_url,
        "description_text": row.description_text,
        "salary": row.salary,
        "required_qualifications": row.required_qualifications,
        "preferred_qualifications": row.preferred_qualifications,
        "date_kind": row.date_kind,
        "workplace_type": row.workplace_type,
        "url_key": row.url_key,
        "fingerprint": row.fingerprint,
        "source": row.source,
        "fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
        "is_open": row.is_open,
        "first_seen_at": row.first_seen_at.isoformat() if row.first_seen_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "raw": raw,
    }


def _apply_record(row: Job, record: JobRecord, now: datetime) -> bool:
    """Copy a record onto a row; return True when something changed."""
    changed = False
    values = {
        "company": record.company,
        "company_slug": record.company_slug,
        "ats": record.ats,
        "ats_job_id": record.ats_job_id,
        "title": record.title,
        "location": record.location,
        "remote": record.remote,
        "department": record.department,
        "employment_type": record.employment_type,
        "posted_at": record.posted_at,
        "updated_at": record.updated_at,
        "url": record.url,
        "url_key": normalize_url(record.url),
        "apply_url": record.apply_url,
        "description_text": record.description_text,
        "salary": record.salary,
        "required_qualifications": record.required_qualifications,
        "preferred_qualifications": record.preferred_qualifications,
        "source": record.source,
        "raw_json": json.dumps(record.raw, ensure_ascii=False),
        "fetched_at": record.fetched_at,
        "last_seen_at": now,
    }
    for key, value in values.items():
        if getattr(row, key) != value:
            setattr(row, key, value)
            changed = True
    if not row.is_open:
        row.is_open = True
        row.closed_at = None
        changed = True
    return changed


def _jsonl_line(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False) + "\n"


def sync_companies(
    settings: Settings,
    companies: Iterable[CompanyConfig],
    filters: Filters,
    *,
    use_cache: bool = True,
    limit: int = 500,
    out_dir: Path | None = None,
    auto_discover: bool = True,
    log: Any = None,
) -> list[CompanySyncResult]:
    """Run one sync over ``companies`` and return per-company results."""
    out = Path(out_dir) if out_dir else settings.resolved_ats_out_dir
    out.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    client = AtsHttpClient(
        cache_dir=settings.resolved_ats_cache_dir,
        use_cache=use_cache,
        cache_ttl_seconds=settings.ats_cache_ttl_hours * 3600,
        timeout=settings.ats_timeout_seconds,
        max_retries=settings.ats_max_retries,
        min_interval_seconds=settings.ats_min_interval_seconds,
        user_agent=settings.ats_user_agent,
    )

    engine = build_engine(settings)
    factory = build_session_factory(engine)
    init_db(engine, factory)

    results: list[CompanySyncResult] = []
    new_lines: list[str] = []
    closed_lines: list[str] = []
    open_lines: list[str] = []

    for company in companies:
        result = CompanySyncResult(company=company.name, ats=company.ats, board=company.board)
        try:
            active = company
            if not active.ats and auto_discover:
                found = discover_for_company(active, client)
                if not found.found:
                    result.status = "skipped"
                    result.notes = found.notes or "no ATS discovered"
                    results.append(result)
                    continue
                active = found.to_company()
                result.ats, result.board = active.ats, active.board
                result.notes = f"discovered {active.ats}:{active.board}"
            if not active.ats:
                result.status = "skipped"
                result.notes = "no ATS configured and discovery disabled"
                results.append(result)
                continue

            provider = get_provider(active.ats)
            records = provider.fetch(active, client, limit=limit)
            deduped: dict[str, JobRecord] = {}
            for record in records:
                if record.title and record.ats_job_id:
                    deduped.setdefault(record.fingerprint, record)
            fetched = list(deduped.values())
            result.jobs_total = len(fetched)
            result.jobs_matching = sum(1 for record in fetched if filters.matches(record, now))

            with factory() as session:
                existing = {
                    row.fingerprint: row
                    for row in session.scalars(
                        select(Job).where(
                            Job.company_slug == active.slug,
                            Job.ats == active.ats,
                        )
                    )
                }
                seen: set[str] = set()
                for record in fetched:
                    seen.add(record.fingerprint)
                    row = existing.get(record.fingerprint)
                    if row is None:
                        row = Job(
                            fingerprint=record.fingerprint,
                            company=record.company,
                            company_slug=record.company_slug,
                            ats=record.ats,
                            ats_job_id=record.ats_job_id,
                            title=record.title,
                            first_seen_at=now,
                            last_seen_at=now,
                            is_open=True,
                            fetched_at=record.fetched_at,
                            raw_json="{}",
                        )
                        _apply_record(row, record, now)
                        session.add(row)
                        result.new += 1
                        new_lines.append(_jsonl_line(_record_payload(record)))
                    else:
                        if _apply_record(row, record, now):
                            result.updated += 1
                        if row.is_open:
                            open_lines.append(_jsonl_line(_row_payload(row)))

                stale = [row for fp, row in existing.items() if fp not in seen]
                if stale and not fetched:
                    # A successful fetch that returns nothing is more likely a
                    # transient/empty board than 100% of roles closing at once.
                    result.status = "empty"
                    result.notes = (
                        (result.notes + "; " if result.notes else "")
                        + f"board returned 0 jobs; kept {len(stale)} existing rows open"
                    )
                else:
                    for row in stale:
                        if row.is_open:
                            row.is_open = False
                            row.closed_at = now
                            result.closed += 1
                            closed_lines.append(_jsonl_line(_row_payload(row)))

                session.commit()
                if result.status == "pending":
                    result.status = "ok"
                if client.last_cache_hit:
                    result.notes = (result.notes + "; " if result.notes else "") + "cache hit"
                if client.last_stale_cache:
                    result.notes = (
                        (result.notes + "; " if result.notes else "") + "used stale cache"
                    )
        except Exception as exc:  # per-company isolation is the point
            result.status = "error"
            result.notes = f"{type(exc).__name__}: {exc}"
        results.append(result)
        if log:
            log(f"{result.company}: {result.status} ({result.jobs_total} jobs) {result.notes}")

    stamp = now.strftime("%Y-%m-%d")
    with factory() as session:
        open_rows = session.scalars(select(Job).where(Job.is_open.is_(True))).all()
        open_lines = [_jsonl_line(_row_payload(row)) for row in open_rows]
    (out / "new.jsonl").write_text("".join(new_lines), encoding="utf-8")
    (out / "closed.jsonl").write_text("".join(closed_lines), encoding="utf-8")
    (out / f"jobs-{stamp}.jsonl").write_text("".join(open_lines), encoding="utf-8")
    report = {
        "generated_at": now.isoformat(),
        "use_cache": use_cache,
        "companies": [item.to_dict() for item in results],
        "totals": {
            "companies": len(results),
            "ok": sum(1 for r in results if r.status == "ok"),
            "empty": sum(1 for r in results if r.status == "empty"),
            "error": sum(1 for r in results if r.status == "error"),
            "skipped": sum(1 for r in results if r.status == "skipped"),
            "jobs_total": sum(r.jobs_total for r in results),
            "jobs_matching": sum(r.jobs_matching for r in results),
            "new": sum(r.new for r in results),
            "updated": sum(r.updated for r in results),
            "closed": sum(r.closed for r in results),
        },
    }
    (out / "sync-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return results


def render_report(results: Iterable[CompanySyncResult]) -> str:
    """Render the RUN_REPORT.md table required by the ingestion brief."""
    rows = list(results)
    lines = [
        "# ATS sync run report",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        "| company | ats | board | status | jobs_total | jobs_matching | notes |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        notes = (row.notes or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {row.company} | {row.ats or '-'} | {row.board or '-'} | "
            f"{row.status} | {row.jobs_total} | {row.jobs_matching} | {notes} |"
        )
    lines.append("")
    return "\n".join(lines)


def report_from_file(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = [
        CompanySyncResult(
            company=item["company"],
            ats=item.get("ats", ""),
            board=item.get("board", ""),
            status=item.get("status", ""),
            jobs_total=int(item.get("jobs_total") or 0),
            jobs_matching=int(item.get("jobs_matching") or 0),
            new=int(item.get("new") or 0),
            updated=int(item.get("updated") or 0),
            closed=int(item.get("closed") or 0),
            notes=item.get("notes", ""),
        )
        for item in data.get("companies", [])
    ]
    return render_report(rows)


def open_jobs_summary(session: Session) -> dict[str, int]:
    rows = session.scalars(select(Job).where(Job.is_open.is_(True))).all()
    by_ats: dict[str, int] = {}
    for row in rows:
        by_ats[row.ats] = by_ats.get(row.ats, 0) + 1
    return dict(sorted(by_ats.items()))
