"""CLI entrypoint for researching startup briefs (Stages 1, 2, 4, 6) and reviewing staged briefs."""

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.services.brief_research import (
    BRIEF_CACHE_DIR,
    BRIEFS_DIR,
    STAGING_DIR,
    research_seed_batch,
    review_staged_brief,
    verify_seed_csv,
)
from scripts.verify_seed import print_verify_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Research startup briefs (Stages 1, 2, 4, 6) into data/briefs/_staging/ and review before promotion."
    )
    parser.add_argument(
        "--seed",
        type=Path,
        help="Path to seed CSV (columns: name, website, discovery_source, discovery_url, github_org, country, ...)",
    )
    parser.add_argument("--slug", help="Optional slug filter when running --seed")
    parser.add_argument("--limit", type=int, default=None, help="Max readable companies to process per batch")
    parser.add_argument("--offset", type=int, default=0, help="Skip the first N readable companies before --limit")
    parser.add_argument(
        "--skip-staged",
        action="store_true",
        help="Skip readable companies that already have a file in _staging/",
    )
    parser.add_argument("--refresh", action="store_true", help="Ignore samples/.cache/brief_sources HTTP cache")
    parser.add_argument(
        "--verify-seed",
        action="store_true",
        help="Run zero-LLM seed verification only (reachability, JS shells, RDAP age, GitHub, public links)",
    )
    parser.add_argument(
        "--out-verified",
        type=Path,
        default=None,
        help="Optional CSV path to write readable verified rows when using --verify-seed",
    )
    parser.add_argument(
        "--review",
        metavar="SLUG",
        help="Print legitimacy signals and source-backed fields for a staged brief, then optionally promote to data/briefs/",
    )
    parser.add_argument(
        "--approve",
        action="store_true",
        help="Explicitly approve promotion during single-brief --review (requires --confirm-promote <slug>; forbidden in --seed batch runs)",
    )
    parser.add_argument(
        "--confirm-promote",
        metavar="SLUG",
        help="Required explicit confirmation naming the reviewed slug when using --approve",
    )
    parser.add_argument("--reject", action="store_true", help="Explicitly mark staged brief rejected during --review")
    parser.add_argument("--staging-dir", type=Path, default=STAGING_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--briefs-dir", type=Path, default=BRIEFS_DIR, help=argparse.SUPPRESS)
    parser.add_argument("--cache-dir", type=Path, default=BRIEF_CACHE_DIR, help=argparse.SUPPRESS)

    args = parser.parse_args(argv)

    if args.seed and (args.approve or args.reject or args.confirm_promote):
        parser.error("--approve, --reject, and --confirm-promote cannot be passed in a --seed batch run.")

    if args.review:
        if args.approve and (not args.confirm_promote or args.confirm_promote.strip() != args.review.strip()):
            parser.error(f"--approve requires explicit --confirm-promote {args.review.strip()} (single-brief human review only).")
        input_fn = None if (args.approve or args.reject) else input
        review_staged_brief(
            slug=args.review,
            approve=args.approve,
            reject=args.reject,
            confirm_slug=args.confirm_promote,
            staging_dir=args.staging_dir,
            briefs_dir=args.briefs_dir,
            input_fn=input_fn,
            output_fn=print,
        )
        return 0

    if args.approve or args.reject or args.confirm_promote:
        parser.error("--approve / --reject / --confirm-promote require single-brief --review <slug>.")

    if not args.seed:
        parser.error("Provide either --seed <path.csv> or --review <slug>.")

    if args.verify_seed:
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

    batch = research_seed_batch(
        csv_path=args.seed,
        slug_filter=args.slug,
        limit=args.limit,
        offset=args.offset,
        skip_staged=args.skip_staged,
        refresh=args.refresh,
        staging_dir=args.staging_dir,
        cache_dir=args.cache_dir,
    )
    for sk in batch["skipped"]:
        sig_note = f" signals_found={sk['signals_found_count']} {sk['signals_found']}" if "signals_found_count" in sk else ""
        print(
            f"[SKIPPED] {sk['slug']} ({sk['category']}) reason={sk['reason']}{sig_note} llm_calls=0"
        )
    for brief in batch["briefs"]:
        meta = brief.get("_meta") or {}
        leg = brief.get("legitimacy") or {}
        wtd = brief.get("what_they_do") or {}
        wo = brief.get("working_on") or {}
        reg_claim = brief.get("registry_claim")
        reg_label = f"{reg_claim['type']}:{reg_claim['value']}" if isinstance(reg_claim, dict) else "none"
        unknown_fields = meta.get("fields_left_unknown") or []
        print(
            f"[STAGED] {brief['slug']} stage={brief.get('stage')} source={brief.get('seed_source')} "
            f"-> {args.staging_dir / (brief['slug'] + '.json')} | "
            f"signals_found={len(leg.get('signals_found') or [])} "
            f"signals_missing={len(leg.get('signals_missing') or [])} "
            f"facts={len(wtd.get('stated_facts') or [])} "
            f"dropped_facts={wtd.get('dropped_unverified_facts', 0)} "
            f"working_on={len(wo.get('items') or [])} "
            f"hard_problems={len(wo.get('hard_problems') or [])} "
            f"registry_claim={reg_label} "
            f"llm_calls={meta.get('llm_calls', 0)} "
            f"unknown_fields={unknown_fields}"
        )
    s = batch["summary"]
    unk_counts = s["fields_left_unknown"]["counts_by_field"]
    print(
        f"\n[RUN SUMMARY] companies_processed={s['companies_processed']} "
        f"(skipped={s['companies_skipped']}) | llm_calls={s['llm_calls']} | "
        f"facts_dropped_unverified={s['facts_dropped_unverified']} "
        f"(working_on_dropped={s['working_on_dropped_unverified']}, "
        f"hard_problems_dropped={s['hard_problems_dropped_unverified']}) | "
        f"fields_left_unknown={unk_counts}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
