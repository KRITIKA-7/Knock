import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pydantic import ValidationError
from backend.app.config import get_model_strength, settings, split_fetched_detail
from backend.app.schemas import EvidenceReport, GitHubProfile, ResumeProfile, StartupProfile
from backend.app.services.evidence_checker import PROMPT_VERSION as REPORT_PROMPT_VERSION, check_resume
from backend.app.services.fit_scorer import score_fit
from backend.app.services.llm_client import (
    format_cache_summary,
    reset_llm_cache_stats,
    set_llm_cache_enabled,
)
from backend.app.services.question_generator import (
    generate_questions,
    load_persisted_fit_and_qset,
    save_persisted_fit_and_qset,
    split_repo_path_and_snippet,
)

CACHE_DIR = ROOT / "samples" / ".cache"
STARTUPS_DIR = ROOT / "data" / "test_fixtures" / "startups"


def _report_cache_path(resume: ResumeProfile, github: GitHubProfile) -> Path:
    content_hash = hashlib.sha256(
        f"{resume.model_dump_json()}|{github.model_dump_json()}".encode("utf-8")
    ).hexdigest()
    key = hashlib.sha256(
        f"{content_hash}|{settings.gemini_model}|{REPORT_PROMPT_VERSION}".encode("utf-8")
    ).hexdigest()[:16]
    return CACHE_DIR / f"report_{key}.json"


def _load_or_run_report(
    resume: ResumeProfile,
    github: GitHubProfile,
    no_cache: bool = False,
) -> tuple[EvidenceReport, bool]:
    cache_file = _report_cache_path(resume, github)
    if not no_cache and cache_file.exists():
        try:
            return EvidenceReport.model_validate_json(cache_file.read_text(encoding="utf-8")), True
        except (ValidationError, ValueError):
            pass

    report = check_resume(resume, github)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report, False


def safe_print(*args, **kwargs):
    text = " ".join(str(a) for a in args)
    sanitized = re.sub(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", "[email-redacted]", text)
    print(sanitized, **kwargs)


def _print_qset(qset, problem_map, title_prefix=""):
    prefix = f"{title_prefix} " if title_prefix else ""
    safe_print("=" * 70)
    safe_print(f"{prefix}Candidates: generated={qset.candidates_generated}, verified={qset.questions_verified}, dropped={qset.questions_dropped}")
    safe_print(
        f"{prefix}Models: generator={qset.model}, verifier={qset.verifier_model} | Prompt: {qset.prompt_version}"
    )
    safe_print(
        f"{prefix}Fetches: count={qset.fetch_count} (cached={qset.cached_fetches}) | llm_calls={qset.llm_calls}"
    )

    safe_print(f"\n{prefix}Files Offered ({len(qset.files_offered)}):")
    if qset.files_offered:
        for f in qset.files_offered:
            safe_print(f"  * {f}")
    else:
        safe_print("  (none)")

    # Requirement D11: Dedupe the dropped-file lists (no repeated paths), group by reason, and cap each reason group at 5 printed examples
    safe_print(f"\n{prefix}Files Dropped by Reason ({len(qset.files_dropped)}):")
    if qset.files_dropped:
        seen_files: set[str] = set()
        by_reason: dict[str, list[str]] = {}
        for fd in qset.files_dropped:
            f = fd.get("file", "")
            r = fd.get("reason", "")
            if f in seen_files:
                continue
            seen_files.add(f)
            by_reason.setdefault(r, []).append(f)
        for r, files in by_reason.items():
            safe_print(f"  Reason: {r} ({len(files)} files)")
            for f in files[:5]:
                safe_print(f"    * {f}")
            if len(files) > 5:
                safe_print(f"    * ... and {len(files) - 5} more files")
    else:
        safe_print("  (none)")

    # Requirement C8: Confirmed files qualify and are labeled "candidate-confirmed" in output
    if getattr(qset, "candidate_confirmed_files", None):
        safe_print(f"\n{prefix}Candidate-Confirmed Files ({len(qset.candidate_confirmed_files)}):")
        for f in qset.candidate_confirmed_files:
            safe_print(f"  * {f}: candidate-confirmed")

    # Requirement D12: For any startup with 0 pairs, print the claim-level reason
    if getattr(qset, "claim_level_reasons", None):
        safe_print(f"\n{prefix}Claim-Level Reasons (0 pairs formed):")
        for clr in qset.claim_level_reasons:
            safe_print(f"  * {clr}")

    if qset.dropped_questions:
        safe_print(f"\n{prefix}Dropped Questions ({len(qset.dropped_questions)}):")
        for dq in qset.dropped_questions:
            files_str = ", ".join(dq.cited_files) if dq.cited_files else "-"
            safe_print(
                f"  - [{dq.id}] {dq.project_name} -> {dq.startup_problem_id} | Verdict: {dq.verdict} | Angle: {dq.angle or 'unassigned'} | File(s): {files_str}"
            )
            safe_print(f"    Text: {dq.text}")
            safe_print(f"    Reason: {dq.reason}")
            if dq.quoted_lines:
                safe_print(f"    Quoted Lines:\n      {dq.quoted_lines.strip()}")
    elif qset.dropped_verdict_reasons:
        safe_print(f"\n{prefix}Dropped Verdict Reasons:")
        for r in qset.dropped_verdict_reasons:
            safe_print(f"  - {r}")

    if qset.weak_match:
        safe_print("\n" + "=" * 70)
        safe_print(f"{prefix}WEAK MATCH: True (questions=[])")
        safe_print(f"Reason: {qset.reason}")
        safe_print(f"\n{prefix}Stage Funnel:")
        safe_print(f"  * Pairs considered: {qset.pairs_considered}")
        safe_print(f"  * Files checked: {qset.files_checked}")
        safe_print(f"  * Files dropped (commit check): {qset.files_dropped_commit}")
        safe_print(f"  * Files dropped (ranker): {qset.files_dropped_ranker}")
        safe_print(f"  * Candidate questions generated: {qset.candidates_generated}")
        safe_print(f"  * Candidates dropped (verifier): {qset.candidates_dropped_verifier}")
        if qset.real_cause:
            safe_print(f"Real Cause: {qset.real_cause}")
        safe_print("\nClosest Verified Work:")
        if qset.closest_verified_work:
            for item in qset.closest_verified_work:
                safe_print(f"  - {item}")
        else:
            safe_print("  - None")

        if getattr(qset, "withheld_questions", None):
            safe_print(f"\n{prefix}Withheld Verified Questions ({len(qset.withheld_questions)}) [Weak Match]:")
            for q in qset.withheld_questions:
                prob = problem_map.get(q.startup_problem_id)
                prob_title = prob.title if prob else q.startup_problem_id
                cited_paths = []
                for ref in q.grounded_in:
                    fpath, _ = split_repo_path_and_snippet(ref.detail)
                    cited_paths.append(fpath if fpath else ref.detail)
                safe_print("-" * 70)
                safe_print(
                    f"[{q.id} (WITHHELD)] Project: {q.project_name} | Angle: {q.angle or 'unassigned'} | Time: {q.time_limit_minutes}m | Context: {q.context_chars} chars"
                )
                safe_print(f"Startup Problem ({q.startup_problem_id}): {prob_title}")
                safe_print(f"Cited File Path(s): {', '.join(cited_paths)}")
                if q.verification_verdict:
                    safe_print(f"Verifier ({q.verification_verdict}): {q.verification_reason}")
                if q.verification_quoted_lines:
                    safe_print(f"Verifier Quoted Lines:\n  {q.verification_quoted_lines.strip()}")
                safe_print(f"Question:\n{q.text}")
                safe_print("Grounded In:")
                for ref in q.grounded_in:
                    safe_print(f"  - [{ref.kind}] {ref.detail}")
        safe_print("=" * 70)
        return

    safe_print(f"\n{prefix}Verified Questions ({len(qset.questions)}):")
    for q in qset.questions:
        prob = problem_map.get(q.startup_problem_id)
        prob_title = prob.title if prob else q.startup_problem_id
        cited_paths = []
        for ref in q.grounded_in:
            fpath, _ = split_repo_path_and_snippet(ref.detail)
            cited_paths.append(fpath if fpath else ref.detail)

        safe_print("-" * 70)
        safe_print(
            f"[{q.id}] Project: {q.project_name} | Angle: {q.angle or 'unassigned'} | Time: {q.time_limit_minutes}m | Context: {q.context_chars} chars"
        )
        safe_print(f"Startup Problem ({q.startup_problem_id}): {prob_title}")
        safe_print(f"Cited File Path(s): {', '.join(cited_paths)}")
        if q.context_preview:
            preview_clean = q.context_preview[:300].strip()
            safe_print(f"Context (first 300 chars):\n{preview_clean}")
        if q.verification_verdict:
            safe_print(f"Verifier ({q.verification_verdict}): {q.verification_reason}")
        if q.verification_quoted_lines:
            safe_print(f"Verifier Quoted Lines:\n  {q.verification_quoted_lines.strip()}")
        safe_print(f"Question:\n{q.text}")
        safe_print("Grounded In:")
        for ref in q.grounded_in:
            safe_print(f"  - [{ref.kind}] (independent={ref.independent}) {ref.detail}")
    safe_print("=" * 70)


def check_verifier_model_matches_env():
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    from dotenv import dotenv_values
    vals = dotenv_values(str(env_file))
    env_verifier = (vals.get("VERIFIER_MODEL") or "").strip()
    safe_print(f"Verifier model check: {settings.VERIFIER_MODEL} (matches .env: {env_verifier})")
    if env_verifier and settings.VERIFIER_MODEL != env_verifier:
        safe_print(
            f"ERROR: Verifier model '{settings.VERIFIER_MODEL}' differs from .env '{env_verifier}'. Stopping.",
            file=sys.stderr,
        )
        sys.exit(1)
    v_strength = get_model_strength(settings.VERIFIER_MODEL)
    g_strength = get_model_strength(settings.gemini_model)
    if v_strength <= g_strength:
        safe_print(
            f"ERROR: Verifier model '{settings.VERIFIER_MODEL}' (strength={v_strength}) must be stronger than generator '{settings.gemini_model}' (strength={g_strength}). Stopping.",
            file=sys.stderr,
        )
        sys.exit(1)


def main():
    check_verifier_model_matches_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("args", nargs="*")
    parser.add_argument("--resume-json", default=None)
    parser.add_argument("--github-json", default=None)
    parser.add_argument("--startup", default=None)
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument("--no-llm-cache", action="store_true")
    parser.add_argument("--fresh", action="store_true", help="Bypass persisted fit and question cache and regenerate")
    parser.add_argument("--confirm-email", default=None, help="Candidate confirmed email address")
    parser.add_argument("--retry-test", action="store_true", help="Demonstrate retry exclusion by running a second generation with previous questions")
    args = parser.parse_args()

    reset_llm_cache_stats()
    set_llm_cache_enabled(not args.no_llm_cache)

    resume_path = args.resume_json
    github_path = args.github_json
    startup_slug = args.startup

    if len(args.args) == 3:
        resume_path, github_path, startup_slug = args.args
    elif len(args.args) == 1 and startup_slug is None:
        startup_slug = args.args[0]
    elif args.args:
        raise ValueError("Pass <resume_json> <github_json> <startup_slug> or use --resume-json/--github-json/--startup")

    if not resume_path or not github_path or not startup_slug:
        raise ValueError("Missing required resume JSON, github JSON, or startup slug")

    resume = ResumeProfile.model_validate_json(
        Path(resume_path).expanduser().resolve().read_text(encoding="utf-8")
    )
    github = GitHubProfile.model_validate_json(
        Path(github_path).expanduser().resolve().read_text(encoding="utf-8")
    )
    startup_file = STARTUPS_DIR / f"{startup_slug}.json"
    if not startup_file.exists():
        raise FileNotFoundError(f"Startup profile not found: {startup_file}")
    startup = StartupProfile.model_validate_json(startup_file.read_text(encoding="utf-8"))

    resume_p = Path(resume_path).expanduser().resolve()
    cand_id = resume_p.parent.name
    if not re.match(r"^[A-Za-z0-9_-]{1,64}$", cand_id) or cand_id in ("candidates", ".cache"):
        cand_id = "test_candidate"

    report, from_cache = _load_or_run_report(resume, github, no_cache=args.no_cache)

    confirmed_emails = {args.confirm_email} if args.confirm_email else None

    # Requirement D10: Persist fit and questions per (candidate, startup, attempt). Add --fresh to regenerate; print "persisted" and 0 LLM calls when loaded.
    persisted = load_persisted_fit_and_qset(cand_id, startup.slug, attempt=1) if (not args.fresh and not args.no_cache) else None
    if persisted is not None:
        fit_result, qset = persisted
        fit_from_cache = "persisted"
        qset_from_cache = "persisted"
        fit_llm_calls = 0
        qset_llm_calls = 0
        total_llm_calls = 0
    else:
        fit_result = score_fit(report, startup)
        qset = generate_questions(fit_result, startup, report=report, github=github, confirmed_emails=confirmed_emails)
        save_persisted_fit_and_qset(cand_id, startup.slug, 1, fit_result, qset)
        fit_from_cache = "fresh"
        qset_from_cache = "fresh"
        fit_llm_calls = fit_result.llm_calls
        qset_llm_calls = qset.llm_calls
        total_llm_calls = fit_llm_calls + qset_llm_calls

    problem_map = {p.id: p for p in startup.hard_problems}
    match_status = "Weak Match" if fit_result.weak_match else "Match Found"
    direct_count = sum(1 for m in fit_result.matches if m.relation == "direct")
    adjacent_count = sum(1 for m in fit_result.matches if m.relation == "adjacent")
    transfer_count = sum(1 for m in fit_result.matches if m.relation == "transferable")

    safe_print(f"Startup: {startup.name} ({startup.slug}) | Domain: {startup.domain}")
    safe_print(
        f"Report source: {'cache' if from_cache else 'fresh'} | Fit source: {fit_from_cache} | Questions source: {qset_from_cache} | Fit: {match_status} ({direct_count} direct, {adjacent_count} adjacent, {transfer_count} transferable)"
    )
    safe_print(
        f"Total LLM calls: fit={fit_llm_calls}, questions={qset_llm_calls}, combined={total_llm_calls}"
    )
    print(format_cache_summary(CACHE_DIR))

    _print_qset(qset, problem_map, title_prefix="[ATTEMPT 1]")

    if args.retry_test:
        session_qset = qset
        target_startup = startup
        target_problem_map = problem_map

        if qset.weak_match or not qset.questions:
            print("\n" + "#" * 70)
            print(f"# Note: {startup.name} ended in weak match (no active session to retry).")
            print("# Finding a startup that yields an active test session to test retry exclusion...")
            print("#" * 70)
            for candidate_slug in ["verifield", "pulsequeue", "ledgernest", "hyperbase", "tensorforge", "voltcore"]:
                if candidate_slug == startup.slug:
                    continue
                s_file = STARTUPS_DIR / f"{candidate_slug}.json"
                if not s_file.exists():
                    continue
                s_prof = StartupProfile.model_validate_json(s_file.read_text(encoding="utf-8"))
                c_fit = score_fit(report, s_prof)
                c_qset = generate_questions(c_fit, s_prof, report=report, github=github)
                if not c_qset.weak_match and c_qset.questions:
                    print(f"Found active session candidate: {s_prof.name} ({s_prof.slug}) with {len(c_qset.questions)} verified questions!")
                    session_qset = c_qset
                    target_startup = s_prof
                    target_problem_map = {p.id: p for p in s_prof.hard_problems}
                    _print_qset(session_qset, target_problem_map, title_prefix="[ATTEMPT 1 - SESSION FOUND]")
                    break

        if not session_qset.weak_match and session_qset.questions:
            print("\n" + "#" * 70)
            print(f"# RETRY ATTEMPT TEST ON {target_startup.name}: Passing previous questions to exclude used files & angles")
            print("#" * 70)
            prev_files = [split_repo_path_and_snippet(ref.detail)[0] for q in session_qset.questions for ref in q.grounded_in if ref.kind == "fetched_file"]
            prev_angles = [q.angle for q in session_qset.questions if q.angle]
            print(f"Previous Questions Excluded Files: {prev_files}")
            print(f"Previous Questions Excluded Angles: {prev_angles}")

            persisted_retry = load_persisted_fit_and_qset(cand_id, target_startup.slug, attempt=2) if not args.no_cache else None
            if persisted_retry is not None:
                retry_fit, retry_qset = persisted_retry
                print("[RETRY ATTEMPT] Loaded from persisted cache (attempt 2)")
            else:
                retry_fit = score_fit(report, target_startup)
                retry_qset = generate_questions(
                    retry_fit, target_startup, report=report, github=github, previous_questions=session_qset.questions
                )
                save_persisted_fit_and_qset(cand_id, target_startup.slug, 2, retry_fit, retry_qset)
            _print_qset(retry_qset, target_problem_map, title_prefix="[RETRY ATTEMPT]")
        else:
            print("\nNo startups produced an active session with current profile; retry exclusion could not run.")


if __name__ == "__main__":
    main()
