"""Diagnostic: what do fresh REMOTE postings look like right now, and why did none clear the bar?

In-memory only: no CSV written, seen-jobs registry untouched.
"""
import sys
sys.path.insert(0, r"C:\code\local-job-agent")

from backend.config.settings import get_settings
from backend.providers.job_sources import default_sources
from backend.services.job_scraper import (
    SeenStore,
    build_search_profile,
    filter_and_rank,
)

settings = get_settings()
db = settings.get_local_session()
try:
    profile = build_search_profile(db)
finally:
    db.close()

postings = []
for source in default_sources(
    greenhouse_boards=settings.greenhouse_board_list,
    lever_boards=settings.lever_board_list,
    ashby_boards=settings.ashby_board_list,
    workday_sites=settings.workday_board_list,
):
    try:
        postings.extend(source.fetch(limit=100))
    except Exception as exc:
        print(f"  ({source.name} failed: {exc})")

from datetime import datetime, timedelta, timezone

now = datetime.now(timezone.utc)
cutoff = now - timedelta(hours=24)
remote_fresh = [
    p for p in postings
    if p.posted_at and cutoff <= p.posted_at <= now + timedelta(minutes=5)
    and ((p.remote or "remote" in f"{p.location} {p.title}".lower()))
]
print(f"fresh remote postings in window: {len(remote_fresh)}\n")

ranked, stats = filter_and_rank(
    postings, profile, hours=24, remote_only=True, min_score=0, min_match_percent=0,
)
print("any-keyword-hit remote postings (top 10):")
for p, score, matched, pct in ranked[:10]:
    print(f"  score={score:<2} {p.title[:48]:48} @ {p.company[:16]:16} matched={';'.join(matched)[:50]}")

if not ranked:
    print("  (none — no fresh remote posting mentions ANY resume keyword right now)")
print("\nkeyword hits needed to pass: score >= 2 (min-score) AND >= 60% of best match")
