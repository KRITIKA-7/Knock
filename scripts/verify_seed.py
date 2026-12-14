"""Zero-LLM seed CSV verification script (reachability, JS shells, RDAP domain age, GitHub, public links)."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.services.brief_research import BRIEF_CACHE_DIR, verify_seed_csv


def print_verify_report(report: dict) -> None:
    s = report["summary"]
    for row in report["rows"]:
        tag = row["category"].upper()
        age = f"{row['domain_age_days']}d" if isinstance(row.get("domain_age_days"), int) else "n/a"
        gh = row.get("github_org") or "-"
        social = "yes" if row.get("has_social_link") else "no"
        stage = row.get("stage") or "-"
        extra = f" | {row['reason']}" if row.get("reason") else ""
        print(
            f"[{tag:13}] {row['slug']:22} stage={stage:11} status={str(row['status_code']):4} "
            f"chars={row['text_chars']:5} age={age:6} gh={gh:14} social={social}{extra}"
        )

    unreachable_rows = [r for r in report["rows"] if r["category"] == "unreachable"]
    blocked_rows = [r for r in report["rows"] if r["category"] == "blocked"]
    if unreachable_rows:
        print(f"\nUnreachable ({len(unreachable_rows)} — DNS/connection/host error):")
        for r in unreachable_rows:
            print(f"  - {r['slug']} ({r['website']}): {r['reason']}")
    if blocked_rows:
        print(f"\nBlocked ({len(blocked_rows)} — 403/429/CAPTCHA/size-cap/policy):")
        for r in blocked_rows:
            print(f"  - {r['slug']} ({r['website']}): {r['reason']}")

    print(
        f"\nSummary (total={s['total']}, llm_calls={s['llm_calls']}): "
        f"readable={s['readable_count']}/{s['total']} ({s['readable_pct']}%), "
        f"js_shell={s['js_only_shell_count']} ({s['js_only_shell_pct']}%), "
        f"blocked={s['blocked_count']} ({s['blocked_pct']}%), "
        f"parked={s['parked_count']}, "
        f"unreachable={s['unreachable_count']} ({s['unreachable_pct']}%), "
        f"domain_age={s['with_domain_age_count']} ({s['with_domain_age_pct']}%), "
        f"github={s['with_github_count']} ({s['with_github_pct']}%), "
        f"social_link={s['with_social_contact_count']} ({s['with_social_contact_pct']}%)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify startup seed CSV reachability & legitimacy prerequisites without spending LLM calls."
    )
    parser.add_argument("--seed", type=Path, required=True, help="Seed CSV path")
    parser.add_argument("--slug", help="Optional single slug filter")
    parser.add_argument("--limit", type=int, default=None, help="Optional row cap")
    parser.add_argument("--refresh", action="store_true", help="Ignore HTTP cache")
    parser.add_argument("--out-verified", type=Path, default=None, help="Write readable-only rows to CSV")
    parser.add_argument("--cache-dir", type=Path, default=BRIEF_CACHE_DIR, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    report = verify_seed_csv(
        csv_path=args.seed,
        slug_filter=args.slug,
        limit=args.limit,
        refresh=args.refresh,
        cache_dir=args.cache_dir,
        out_verified_csv=args.out_verified,
    )
    print_verify_report(report)
    if args.out_verified is not None:
        print(f"Wrote readable rows -> {args.out_verified}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
