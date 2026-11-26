"""Diagnostic: score every in-window posting and show the near-misses.

Fetches once from all sources, applies the age/geo/seniority filters,
scores with NO match threshold, and prints the top of the ranking with
explanations. Dumps the full scored list to
``data/exports/debug_scored.json`` so retuning never needs a refetch.

Read-only with respect to the seen-jobs registry: nothing is marked.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config.settings import get_settings  # noqa: E402
from backend.providers.job_sources import default_sources  # noqa: E402
from backend.services.job_scraper import build_search_profile, filter_and_rank  # noqa: E402


def main() -> int:
    settings = get_settings()
    settings.ensure_directories()
    db = settings.get_local_session()
    try:
        profile = build_search_profile(db)
    finally:
        db.close()

    print(f"Core skills (scoring denominator): {', '.join(profile.core_skills)}\n")

    all_postings = []
    for source in default_sources(
        greenhouse_boards=settings.greenhouse_board_list,
        lever_boards=settings.lever_board_list,
        ashby_boards=settings.ashby_board_list,
        workday_sites=settings.workday_board_list,
    ):
        try:
            fetched = source.fetch(limit=100)
            print(f"  {source.name}: {len(fetched)}")
            all_postings.extend(fetched)
        except Exception as exc:  # noqa: BLE001
            print(f"  {source.name}: FAILED ({exc})")

    print(f"\nTotal fetched: {len(all_postings)}")
    ranked, stats = filter_and_rank(all_postings, profile, min_match_percent=0)
    print(f"In-window + US + non-senior (no match floor applied): {len(ranked)}")
    print("\nTop 25 by absolute match:\n")
    for posting, percent, matched, explanation in ranked[:25]:
        print(f"[{percent:>3}%] {posting.title[:58]} @ {posting.company[:22]} ({posting.source})")
        print(f"        {explanation[:115]}")
        print(f"        {posting.url[:100]}")

    dump = [
        {
            "percent": percent,
            "title": posting.title,
            "company": posting.company,
            "source": posting.source,
            "location": posting.location,
            "url": posting.url,
            "explanation": explanation,
        }
        for posting, percent, _matched, explanation in ranked
    ]
    out = settings.resolved_data_dir / "exports" / "debug_scored.json"
    out.write_text(json.dumps(dump, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\nFull scored list ({len(dump)}) saved to: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
