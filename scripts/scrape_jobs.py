"""CLI: scrape jobs matching the resume profile and save a CSV.

Examples (from the repo root, using the project venv):

    .\\.venv\\Scripts\\python.exe scripts\\scrape_jobs.py
    .\\.venv\\Scripts\\python.exe scripts\\scrape_jobs.py --min-age 0 --max-age 72 --keywords python fastapi

Keywords come from the newest candidate profile in the local database
(uploaded resume), optionally extended with --keywords. With no profile
and no --keywords, all in-window postings are exported unranked.

The scheduled task runs:
    scripts\\scrape_jobs.py --min-age 0 --max-age 72 --min-match 60
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from backend.config.settings import get_settings  # noqa: E402
from backend.providers.job_sources import default_sources  # noqa: E402
from backend.services.job_scraper import SeenStore, build_search_profile, run_scrape  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Scrape US jobs matching the resume and save a CSV.")
    parser.add_argument("--min-age", type=float, default=None, help="Minimum posting age in hours (default: 0; 0 includes just-posted jobs)")
    parser.add_argument("--max-age", type=float, default=None, help="Maximum posting age in hours (default: 72; exclude jobs older than this)")
    parser.add_argument("--keywords", nargs="*", default=[], help="Extra keywords to match against (in addition to the resume profile)")
    parser.add_argument("--limit", type=int, default=100, help="Max postings fetched per source (default: 100)")
    parser.add_argument("--min-match", type=int, default=60, help="Keep only jobs scoring at least this absolute match percent against the resume (default: 60)")
    parser.add_argument("--location", default="", help="Keep only postings whose location contains this substring (remote postings always pass)")
    parser.add_argument("--remote-only", action="store_true", help="Keep only remote postings (US-only geo filter is always applied)")
    parser.add_argument("--no-us-only", action="store_true", help="Disable the strict US-only geographic filter (not recommended)")
    parser.add_argument("--exclude-titles", default=None, help="Comma-separated title words to exclude (default: manager,director,head of,vp,vice president,staff,principal,distinguished,chief,ciso)")
    args = parser.parse_args()

    settings = get_settings()
    settings.ensure_directories()

    min_age = settings.min_age_hours if args.min_age is None else args.min_age
    max_age = settings.max_age_hours if args.max_age is None else args.max_age
    max_age = max(max_age, min_age)

    db = settings.get_local_session()
    try:
        profile = build_search_profile(db, extra_keywords=args.keywords)
    finally:
        db.close()

    print(f"Search keywords: {', '.join(profile.all_keywords) or '(none — exporting all in-window postings)'}")
    print(f"Posting-age window: {min_age:g}-{max_age:g} hours old; US-only: {not args.no_us_only}")
    print("Fetching from public job APIs (arbeitnow, remoteok, jobicy, greenhouse, lever, ashby, workday) ...")

    result = run_scrape(
        profile=profile,
        min_age_hours=min_age,
        max_age_hours=max_age,
        output_dir=settings.resolved_data_dir / "exports",
        sources=default_sources(
            greenhouse_boards=settings.greenhouse_board_list,
            lever_boards=settings.lever_board_list,
            ashby_boards=settings.ashby_board_list,
            workday_sites=settings.workday_board_list,
        ),
        limit_per_source=args.limit,
        location_contains=args.location or None,
        min_match_percent=args.min_match,
        seen_store=SeenStore(settings.resolved_data_dir / "exports" / "seen_jobs.json"),
        remote_only=args.remote_only,
        us_only=not args.no_us_only,
        exclude_title_words=(
            {w.strip().lower() for w in args.exclude_titles.split(",") if w.strip()}
            if args.exclude_titles is not None
            else settings.title_exclude_list
        ),
    )

    print(f"\nFetched: {result.total_fetched} postings")
    print(f"Qualifying (exported): {result.matched}")
    print("--- Exclusion funnel ---")
    print(f"  No parseable date:            {result.skipped_no_date}")
    print(f"  Too young (< {min_age:g}h):            {result.too_young}")
    print(f"  Too old (> {max_age:g}h):             {result.too_old}")
    print(f"  Not US-based:                 {result.not_us}")
    print(f"  Not remote (remote-only on):  {result.not_remote}")
    print(f"  Seniority track (mgr/staff…): {result.seniority_excluded}")
    print(f"  Below {args.min_match}% match:                {result.below_match}")
    print(f"  Already exported previously:  {result.already_seen}")
    print(f"  Duplicates removed:           {result.duplicates}")
    for source, count in result.per_source.items():
        print(f"  source {source}: {count}")
    for error in result.errors:
        print(f"  warning: {error}")
    print(f"\nCSV saved to: {result.csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
