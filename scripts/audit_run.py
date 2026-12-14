import argparse
from collections import defaultdict
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[5] / "Projects" / "Knock"
if not ROOT.exists():
    ROOT = Path.cwd()
sys.path.insert(0, str(ROOT))

from backend.app.config import settings


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect Knock run telemetry, models per stage, and founder-view test audit.")
    parser.add_argument("--user", default=None, help="GitHub username (defaults to latest active session user or Sahith69)")
    args = parser.parse_args()

    db_path = ROOT / "knock.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    if args.user:
        cand = cur.execute(
            "SELECT * FROM candidates WHERE lower(github_username) = lower(?) ORDER BY created_at DESC LIMIT 1",
            (args.user.strip().lstrip("@"),),
        ).fetchone()
    else:
        cand = cur.execute(
            "SELECT c.* FROM candidates c LEFT JOIN test_sessions ts ON ts.candidate_id = c.id "
            "ORDER BY (ts.created_at IS NOT NULL) DESC, COALESCE(ts.created_at, c.analysis_updated_at, c.created_at) DESC LIMIT 1"
        ).fetchone()

    if cand is None:
        print("No candidate found in knock.db.")
        return

    cid = cand["id"]
    print(f"=== Run Audit for @{cand['github_username']} (candidate_id={cid}) ===")
    print(
        f"Config: ENV={settings.env} | OFFLINE_STUBS={settings.offline_stubs} | "
        f"CACHE={settings.llm_cache_enabled} | GEMINI_MODEL={settings.GEMINI_MODEL} | "
        f"VERIFIER_MODEL={settings.VERIFIER_MODEL} | SCORER_MODEL={settings.SCORER_MODEL}"
    )

    res_row = cur.execute(
        "SELECT model, prompt_version, created_at FROM resume_profiles WHERE candidate_id = ? ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    rep_row = cur.execute(
        "SELECT model, prompt_version, evidence_gate_passed, report_data, created_at FROM evidence_reports WHERE candidate_id = ? ORDER BY id DESC LIMIT 1",
        (cid,),
    ).fetchone()
    tag_rows = cur.execute(
        "SELECT project_name, domains, source, model, prompt_version FROM project_domain_tags WHERE candidate_id = ? ORDER BY id ASC",
        (cid,),
    ).fetchall()
    fit_rows = cur.execute(
        "SELECT startup_slug, overall, weak_match, fit_data, model, prompt_version FROM fit_results WHERE candidate_id = ? ORDER BY id ASC",
        (cid,),
    ).fetchall()
    sess_rows = cur.execute(
        "SELECT * FROM test_sessions WHERE candidate_id = ? ORDER BY created_at DESC",
        (cid,),
    ).fetchall()
    unlocks = cur.execute(
        "SELECT startup_slug, session_id, created_at FROM unlocks WHERE candidate_id = ? ORDER BY created_at DESC",
        (cid,),
    ).fetchall()
    draft_rows = cur.execute(
        "SELECT session_id, startup_slug, subject, draft_text, cited_facts, hard_problem_id, model, updated_at FROM outreach_drafts WHERE candidate_id = ? ORDER BY updated_at DESC",
        (cid,),
    ).fetchall()
    card_rows = cur.execute(
        "SELECT id, startup_slug, expires_at, revoked_at, view_count, last_viewed_at, created_at FROM proof_cards WHERE candidate_id = ? ORDER BY created_at DESC",
        (cid,),
    ).fetchall()

    print("\n--- Models & DB Counts Per Stage ---")
    if res_row:
        print(f"parse:    model={res_row['model']} (prompt={res_row['prompt_version']})")
    if rep_row:
        rep_data = json.loads(rep_row["report_data"])
        print(
            f"evidence: model={rep_row['model']} | llm_calls={rep_data.get('llm_calls')} | "
            f"fetch_file_calls={rep_data.get('fetch_file_calls')} | gate_passed={bool(rep_row['evidence_gate_passed'])}"
        )
    if tag_rows:
        print(f"domains:  model={tag_rows[0]['model']} | projects_tagged={len(tag_rows)}")
    if fit_rows:
        fit_calls = sum((json.loads(r["fit_data"]) or {}).get("llm_calls", 0) for r in fit_rows)
        print(f"fit:      model={fit_rows[0]['model']} | startups_scored={len(fit_rows)} | llm_calls={fit_calls}")

    telem_path = ROOT / "samples" / ".cache" / "candidates" / cid / "telemetry.jsonl"
    if telem_path.exists():
        events = [json.loads(line) for line in telem_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        by_stage_calls = defaultdict(lambda: {"hits": 0, "misses": 0, "errors": [], "models": set(), "call_s": 0.0})
        stage_totals = {}
        http_503s = []
        for ev in events:
            k = ev.get("kind")
            st = ev.get("stage", "unknown")
            if k == "llm_call":
                b = by_stage_calls[st]
                if ev.get("cache_hit"):
                    b["hits"] += 1
                else:
                    b["misses"] += 1
                if ev.get("model"):
                    b["models"].add(ev["model"])
                b["call_s"] += float(ev.get("elapsed_s") or 0.0)
            elif k == "llm_error":
                by_stage_calls[st]["errors"].append((ev.get("status"), ev.get("attempt"), ev.get("model")))
            elif k == "stage_end":
                stage_totals[st] = ev
            elif k == "http_503":
                http_503s.append(ev)

        print("\n--- Telemetry (LLM Calls, Models, 503s, Timing) ---")
        total_live = 0
        total_hits = 0
        total_err_503 = 0
        for st, b in by_stage_calls.items():
            total_live += b["misses"]
            total_hits += b["hits"]
            c503 = sum(1 for code, _, _ in b["errors"] if code == 503)
            total_err_503 += c503
            print(
                f"  {st:<22} models={sorted(b['models'])} | live_calls={b['misses']} | "
                f"cache_hits={b['hits']} | 503_retries={c503} | errors={b['errors']} | llm_wait={b['call_s']:.2f}s"
            )
        print("Stage wall-clock durations:")
        wall_sum = 0.0
        for st, ev in stage_totals.items():
            dt = float(ev.get("elapsed_s") or 0.0)
            if st != "answer_score_result":
                wall_sum += dt
            extra = f" verifier={ev.get('verifier_model')}" if ev.get("verifier_model") else ""
            print(f"  {st:<22} {dt:.2f}s (model={ev.get('model', '-')}{extra})")
        print(f"Totals: live_llm_calls={total_live}, cache_hits={total_hits}, retried_503={total_err_503}, http_503={len(http_503s)}, recorded_stage_time={wall_sum:.2f}s")
    else:
        print("\n(No telemetry.jsonl found — restart uvicorn cleanly before run to record per-call telemetry.)")

    if sess_rows:
        print("\n--- Founder View Session Audit ---")
        for s in sess_rows:
            qs = json.loads(s["questions"] or "[]")
            ans = json.loads(s["answers"] or "{}")
            fus = json.loads(s["followups"] or "{}")
            fu_ans = json.loads(s["followup_answers"] or "{}")
            scores = json.loads(s["scores"] or "[]")
            sc_map = {x["question_id"]: x for x in scores if isinstance(x, dict)}
            print(
                f"\nSession {s['id']} | startup={s['startup_slug']} | model={s['model']} | "
                f"total={s['total']} | passed={bool(s['passed'])} | used_dispute={bool(s['used_dispute'])}"
            )
            for idx, q in enumerate(qs, start=1):
                qid = q["id"]
                a_txt = ans.get(qid, "")
                f_txt = fu_ans.get(qid, "")
                combined_ans_low = f"{a_txt}\n{f_txt}".lower()
                refs = [g.get("detail") for g in q.get("grounded_in", [])]
                sc = sc_map.get(qid, {})
                print(f"  Q{idx} [{q.get('project_name')}] grounding={refs}")
                print(f"     Question:  {q.get('text')}")
                print(f"     Answer:    {a_txt}")
                print(f"     Follow-up: {fus.get(qid)}")
                print(f"     FU Answer: {f_txt}")
                print(f"     Score:     initial={sc.get('score')} followup={sc.get('followup_score')} combined={sc.get('combined_score')}")
                for dim in sc.get("dimensions", []):
                    quotes = dim.get("quotes") or []
                    matched = [qt for qt in quotes if qt.lower() in combined_ans_low]
                    print(
                        f"       - {dim.get('dimension')}: {dim.get('score')}/3 | "
                        f"quotes_matched_in_answer={len(matched)}/{len(quotes)} | quotes={quotes}"
                    )
    print(f"\nUnlocks recorded: {[dict(u) for u in unlocks]}")
    if draft_rows:
        print("\n--- Outreach Drafts (no founder email stored) ---")
        for d in draft_rows:
            wc = len((d["draft_text"] or "").split())
            print(f"  session={d['session_id']} startup={d['startup_slug']} model={d['model']} words={wc} subject={d['subject']!r}")
            print(f"  body: {d['draft_text']}")
    if card_rows:
        print("\n--- Proof Cards ---")
        for p in card_rows:
            print(f"  id={p['id']} startup={p['startup_slug']} expires={p['expires_at']} revoked={p['revoked_at']} views={p['view_count']} last_viewed={p['last_viewed_at']}")


if __name__ == "__main__":
    main()
