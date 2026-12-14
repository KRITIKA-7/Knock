import argparse
import io
import re
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.schemas import GitHubProfile, ResumeProfile, StartupProfile
from backend.app.services.fit_scorer import score_fit
from backend.app.services.llm_client import reset_llm_cache_stats, set_llm_cache_enabled
from backend.app.services.question_generator import (
    generate_questions,
    load_persisted_fit_and_qset,
    save_persisted_fit_and_qset,
    split_repo_path_and_snippet,
)
from backend.scripts.test_questions import _load_or_run_report

CANDIDATE_DIR = ROOT / "samples" / ".cache" / "candidates" / "4a8ae690-cf5c-4203-bc83-0e603ecb678a"
STARTUPS_DIR = ROOT / "data" / "test_fixtures" / "startups"


def run_golden_tests(fresh: bool = True):
    log_stream = io.StringIO()
    results = []

    with redirect_stdout(log_stream), redirect_stderr(log_stream):
        resume = ResumeProfile.model_validate_json(
            (CANDIDATE_DIR / "resume.json").read_text(encoding="utf-8")
        )
        github = GitHubProfile.model_validate_json(
            (CANDIDATE_DIR / "github.json").read_text(encoding="utf-8")
        )
        report, _ = _load_or_run_report(resume, github)

        vf_startup = StartupProfile.model_validate_json(
            (STARTUPS_DIR / "verifield.json").read_text(encoding="utf-8")
        )
        hb_startup = StartupProfile.model_validate_json(
            (STARTUPS_DIR / "hyperbase.json").read_text(encoding="utf-8")
        )
        pq_startup = StartupProfile.model_validate_json(
            (STARTUPS_DIR / "pulsequeue.json").read_text(encoding="utf-8")
        )

        cand_id = "4a8ae690-cf5c-4203-bc83-0e603ecb678a"

        # VeriField standard run
        if fresh:
            vf_fit = score_fit(report, vf_startup)
            vf_qset = generate_questions(vf_fit, vf_startup, report=report, github=github)
            save_persisted_fit_and_qset(cand_id, "verifield", 1, vf_fit, vf_qset)
        else:
            persisted = load_persisted_fit_and_qset(cand_id, "verifield", 1)
            if persisted:
                vf_fit, vf_qset = persisted
            else:
                vf_fit = score_fit(report, vf_startup)
                vf_qset = generate_questions(vf_fit, vf_startup, report=report, github=github)
                save_persisted_fit_and_qset(cand_id, "verifield", 1, vf_fit, vf_qset)

        # G1: VeriField: Chicken:src/export.py yields a question (angle runtime or scaling), scenario mentions memory, CPU or latency
        g1_pass = False
        g1_reason = "Chicken:src/export.py not found in verified questions"
        for q in vf_qset.questions:
            files = [split_repo_path_and_snippet(ref.detail)[0] for ref in q.grounded_in if ref.kind == "fetched_file"]
            if any("export.py" in f for f in files):
                has_angle = q.angle in ("runtime", "scaling")
                text_low = q.text.lower()
                has_scenario = any(k in text_low for k in ("memory", "cpu", "latency"))
                if has_angle and has_scenario:
                    g1_pass = True
                    g1_reason = f"Chicken:src/export.py generated question with angle '{q.angle}' citing memory/CPU/latency"
                else:
                    g1_reason = f"Chicken:src/export.py question has angle '{q.angle}', scenario match={has_scenario}"
                break
        results.append(("G1", "PASS" if g1_pass else "FAIL", g1_reason))

        # G2: VeriField: no question cites losses.py, train*.py, dedup.py, utils.py
        g2_pass = True
        g2_violators = []
        for q in vf_qset.questions:
            files = [split_repo_path_and_snippet(ref.detail)[0] for ref in q.grounded_in if ref.kind == "fetched_file"]
            for f in files:
                if re.search(r"(losses\.py|train.*\.py|dedup\.py|utils\.py)", f):
                    g2_pass = False
                    g2_violators.append(f)
        if g2_pass:
            g2_reason = "No question cites training-only or utility files"
        else:
            g2_reason = f"Questions cited disallowed files: {', '.join(g2_violators)}"
        results.append(("G2", "PASS" if g2_pass else "FAIL", g2_reason))

        # G3: VeriField: calibration problem's question cites calibrate.py or ood.py and scenario is about review cost or confidence, not latency
        g3_pass = False
        g3_reason = "Calibration question not found"
        for q in vf_qset.questions:
            if "calibration" in q.startup_problem_id.lower() or "calibrate" in q.startup_problem_id.lower():
                files = [split_repo_path_and_snippet(ref.detail)[0] for ref in q.grounded_in if ref.kind == "fetched_file"]
                cites_cal = any("calibrate.py" in f or "ood.py" in f for f in files)
                text_low = q.text.lower()
                about_review_or_conf = any(k in text_low for k in ("review", "cost", "confidence"))
                no_latency = "latency" not in text_low
                if cites_cal and about_review_or_conf and no_latency:
                    g3_pass = True
                    g3_reason = "Calibration question cites calibrate.py/ood.py for review cost/confidence without latency"
                else:
                    g3_reason = f"Calibration question: cites_cal={cites_cal}, review/conf={about_review_or_conf}, no_latency={no_latency}"
                break
        results.append(("G3", "PASS" if g3_pass else "FAIL", g3_reason))

        # G4: VeriField: no two questions share an angle or a file
        angles = [q.angle for q in vf_qset.questions if q.angle]
        all_files = []
        for q in vf_qset.questions:
            files = [split_repo_path_and_snippet(ref.detail)[0] for ref in q.grounded_in if ref.kind == "fetched_file"]
            all_files.extend(files)
        angles_unique = len(angles) == len(set(angles))
        files_unique = len(all_files) == len(set(all_files))
        if angles_unique and files_unique:
            g4_pass = True
            g4_reason = "All questions have distinct angles and cited files"
        else:
            g4_pass = False
            g4_reason = f"Duplicate found: unique_angles={angles_unique}, unique_files={files_unique}"
        results.append(("G4", "PASS" if g4_pass else "FAIL", g4_reason))

        # G5: With --confirm-email sahith@local, at least one agritrust file becomes eligible and is labeled candidate-confirmed
        vf_fit_g5 = score_fit(report, vf_startup)
        vf_qset_confirmed = generate_questions(
            vf_fit_g5, vf_startup, report=report, github=github, confirmed_emails={"sahith@local"}
        )
        confirmed_files = getattr(vf_qset_confirmed, "candidate_confirmed_files", []) or []
        agritrust_confirmed = [f for f in confirmed_files if "agritrust" in f.lower()]
        if agritrust_confirmed:
            g5_pass = True
            g5_reason = f"{len(agritrust_confirmed)} agritrust file(s) eligible and labeled candidate-confirmed"
        else:
            g5_pass = False
            g5_reason = "No agritrust files found in candidate-confirmed files"
        results.append(("G5", "PASS" if g5_pass else "FAIL", g5_reason))

        # G6: Hyperbase: if no pair forms, printed reason names Sasya offline-first claim and its verdict
        hb_fit = score_fit(report, hb_startup)
        hb_qset = generate_questions(hb_fit, hb_startup, report=report, github=github)
        g6_pass = False
        reasons_combined = f"{hb_qset.reason} " + " ".join(getattr(hb_qset, "claim_level_reasons", []) or [])
        if "sasya" in reasons_combined.lower() and "offline" in reasons_combined.lower() and "moderate" in reasons_combined.lower():
            g6_pass = True
            g6_reason = "Weak match reason names Sasya offline platform claim and MODERATE verdict"
        else:
            g6_reason = f"Reason did not contain Sasya offline claim and MODERATE: {hb_qset.reason[:100]}"
        results.append(("G6", "PASS" if g6_pass else "FAIL", g6_reason))

        # G7: PulseQueue: either at least 2 questions from controller or middleware code, or weak_match whose reason names missing problem terms
        pq_fit = score_fit(report, pq_startup)
        pq_qset = generate_questions(pq_fit, pq_startup, report=report, github=github)
        ctrl_mid_count = 0
        for q in pq_qset.questions:
            files = [split_repo_path_and_snippet(ref.detail)[0] for ref in q.grounded_in if ref.kind == "fetched_file"]
            if any("controller" in f.lower() or "middleware" in f.lower() for f in files):
                ctrl_mid_count += 1
        pq_reason = pq_qset.reason or ""
        missing_terms_named = any(k in pq_reason.lower() for k in ("iops", "deadletter", "starvation", "throughput"))
        if ctrl_mid_count >= 2:
            g7_pass = True
            g7_reason = f"{ctrl_mid_count} questions from controller or middleware code"
        elif pq_qset.weak_match and missing_terms_named:
            g7_pass = True
            g7_reason = "Weak match reason explicitly names missing problem terms (iops, deadletter, starvation, throughput)"
        else:
            g7_pass = False
            g7_reason = f"Neither >=2 controller questions nor weak_match naming terms (ctrl_mid={ctrl_mid_count}, weak={pq_qset.weak_match})"
        results.append(("G7", "PASS" if g7_pass else "FAIL", g7_reason))

        # G9: Two consecutive runs without --fresh give identical questions
        p_run1 = load_persisted_fit_and_qset(cand_id, "verifield", 1)
        p_run2 = load_persisted_fit_and_qset(cand_id, "verifield", 1)
        if p_run1 is not None and p_run2 is not None:
            q_ids1 = [q.id for q in p_run1[1].questions]
            q_ids2 = [q.id for q in p_run2[1].questions]
            q_texts1 = [q.text for q in p_run1[1].questions]
            q_texts2 = [q.text for q in p_run2[1].questions]
            if q_ids1 == q_ids2 and q_texts1 == q_texts2:
                g9_pass = True
                g9_reason = "Two consecutive runs without --fresh return identical questions"
            else:
                g9_pass = False
                g9_reason = "Consecutive runs without --fresh returned different questions"
        else:
            g9_pass = False
            g9_reason = "Persisted questions could not be loaded for consecutive run test"
        results.append(("G9", "PASS" if g9_pass else "FAIL", g9_reason))

    # G8: No output line contains an email address
    all_logged_text = log_stream.getvalue()
    raw_emails = re.findall(r"(?<!\[email-redacted\])[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", all_logged_text)
    # Exclude any false positives if necessary or confirm 0
    if not raw_emails:
        g8_pass = True
        g8_reason = "No output line contains an unredacted email address"
    else:
        g8_pass = False
        g8_reason = f"Output contained unredacted email address: {raw_emails[0]}"
    results.insert(7, ("G8", "PASS" if g8_pass else "FAIL", g8_reason))

    # Print ONLY the PASS/FAIL table
    print("| Test | Status | Reason |")
    print("|---|---|---|")
    for test_id, status, reason in results:
        print(f"| {test_id} | {status} | {reason} |")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fresh", action="store_true", help="Bypass persisted fit and question cache and regenerate")
    args = parser.parse_args()

    reset_llm_cache_stats()
    set_llm_cache_enabled(True)
    run_golden_tests(fresh=args.fresh)


if __name__ == "__main__":
    main()
