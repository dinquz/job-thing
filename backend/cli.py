"""Command-line interface for ATS ingestion.

Usage::

    python -m backend.cli sync --all
    python -m backend.cli sync --company gitlab
    python -m backend.cli discover https://boards.greenhouse.io/gitlab --company GitLab
    python -m backend.cli report

The existing scripts under ``scripts/`` are unchanged; this module is the new
additive entry point for ``sync`` / ``discover`` / ``report``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from backend.config.settings import Settings, get_settings
from backend.providers.ats.discovery import discover_company, discover_url
from backend.providers.ats.http import AtsHttpClient
from backend.services.ats_sync import (
    Filters,
    load_companies,
    load_filters,
    render_report,
    report_from_file,
    sync_companies,
)


def _client(settings: Settings, no_cache: bool = False) -> AtsHttpClient:
    return AtsHttpClient(
        cache_dir=settings.resolved_ats_cache_dir,
        use_cache=not no_cache,
        cache_ttl_seconds=settings.ats_cache_ttl_hours * 3600,
        timeout=settings.ats_timeout_seconds,
        max_retries=settings.ats_max_retries,
        min_interval_seconds=settings.ats_min_interval_seconds,
        user_agent=settings.ats_user_agent,
    )


def _select_companies(settings: Settings, args: argparse.Namespace):
    companies = load_companies(Path(args.companies).resolve() if args.companies else settings.resolved_companies_path)
    if args.company:
        wanted = {args.company.strip().lower()}
        companies = [
            company
            for company in companies
            if company.slug.lower() in wanted
            or company.name.lower() in wanted
            or (company.board or "").lower() in wanted
        ]
        if not companies:
            raise SystemExit(f"no company matched '{args.company}'")
    elif not args.all:
        raise SystemExit("choose --all or --company <slug>")
    return companies


def cmd_sync(settings: Settings, args: argparse.Namespace) -> int:
    companies = _select_companies(settings, args)
    filters = load_filters(
        Path(args.filters).resolve() if args.filters else settings.resolved_filters_path
    )
    out_dir = Path(args.out).resolve() if args.out else settings.resolved_ats_out_dir
    results = sync_companies(
        settings,
        companies,
        filters,
        use_cache=not args.no_cache,
        limit=args.limit,
        out_dir=out_dir,
        auto_discover=not args.no_discover,
        log=print,
    )
    report = render_report(results)
    report_path = Path(args.report_path).resolve() if args.report_path else out_dir / "RUN_REPORT.md"
    report_path.write_text(report, encoding="utf-8")
    print(f"\nreport written to {report_path}")
    totals = {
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
    }
    print(json.dumps(totals, indent=2))
    return 0 if totals["error"] == 0 else 1


def cmd_discover(settings: Settings, args: argparse.Namespace) -> int:
    client = _client(settings, no_cache=args.no_cache)
    if args.domain:
        result = discover_company(args.company or args.domain, args.domain, client)
    else:
        result = discover_url(
            args.url, client, company=args.company or "", domain=args.domain or ""
        )
    payload = result.to_dict()
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"company: {payload['company'] or '-'}")
        print(f"ats:     {payload['ats'] or '-'}")
        print(f"board:   {payload['board'] or '-'}")
        print(f"url:     {payload['careers_url'] or '-'}")
        print(f"match:   {payload['confidence']}")
        if payload["notes"]:
            print(f"notes:   {payload['notes']}")
    if args.out:
        Path(args.out).write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    return 0 if result.found else 2


def cmd_report(settings: Settings, args: argparse.Namespace) -> int:
    out_dir = Path(args.out).resolve() if args.out else settings.resolved_ats_out_dir
    source = out_dir / "sync-report.json"
    if not source.exists():
        raise SystemExit(f"no sync report at {source}; run sync first")
    report = report_from_file(source)
    if args.write:
        Path(args.write).write_text(report, encoding="utf-8")
        print(f"report written to {args.write}")
    else:
        print(report)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobpuller",
        description="Polite ATS job ingestion for the local job agent.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sync = sub.add_parser("sync", help="Fetch and persist ATS postings.")
    sync.add_argument("--all", action="store_true", help="Sync every configured company.")
    sync.add_argument("--company", help="Sync one company by slug, name, or board.")
    sync.add_argument("--companies", help="Path to companies.yaml.")
    sync.add_argument("--filters", help="Path to filters.yaml.")
    sync.add_argument("--out", help="Output directory (default: ./out).")
    sync.add_argument("--report-path", help="Where to write RUN_REPORT.md.")
    sync.add_argument("--limit", type=int, default=500, help="Max postings per company.")
    sync.add_argument("--no-cache", action="store_true", help="Bypass the 6h raw-response cache.")
    sync.add_argument("--no-discover", action="store_true", help="Do not auto-discover missing ATS.")
    sync.set_defaults(func=cmd_sync)

    discover = sub.add_parser("discover", help="Detect the ATS behind a careers URL or domain.")
    discover.add_argument("url", nargs="?", default="", help="Careers URL to inspect.")
    discover.add_argument("--domain", help="Company domain to probe instead of a URL.")
    discover.add_argument("--company", help="Company display name.")
    discover.add_argument("--json", action="store_true", help="Print JSON.")
    discover.add_argument("--out", help="Write the result JSON to this path.")
    discover.add_argument("--no-cache", action="store_true")
    discover.set_defaults(func=cmd_discover)

    report = sub.add_parser("report", help="Render the last sync report.")
    report.add_argument("--out", help="Directory containing sync-report.json.")
    report.add_argument("--write", help="Write markdown to this path instead of stdout.")
    report.set_defaults(func=cmd_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    settings = get_settings()
    try:
        return int(args.func(settings, args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
