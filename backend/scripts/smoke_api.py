import argparse
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid
import httpx

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.services.llm_client import CACHE_ROOT_DIR, format_cache_summary

DEFAULT_PDF = Path.home() / "Documents" / "resume.pdf"
DEFAULT_ANSWER_PATH = ROOT / "data" / "test_answers" / "a_specific_correct.txt"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(base_url: str, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=2.0)
            if r.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Server at {base_url} did not become healthy within {timeout}s")


def _assert_no_founder_leak(data: object, context_label: str) -> None:
    text = str(data)
    if "@example.com" in text or "x_handle" in text:
        raise AssertionError(f"Founder contact leaked in {context_label}")


def _assert_uuid4(value: str, label: str) -> None:
    parsed = uuid.UUID(value)
    if parsed.version != 4 or str(parsed) != value:
        raise AssertionError(f"Expected uuid4 string for {label}, got {value!r}")


def _print_step(method: str, path: str, resp: httpx.Response, note: str = "", label: str = "") -> None:
    prefix = f"[{label}] " if label else ""
    suffix = f" | {note}" if note else ""
    print(f"{prefix}[{resp.status_code}] {method:<6} {path}{suffix}")


def _serve_offline_server(port: int) -> None:
    import uvicorn
    from backend.app.main import app
    from backend.app.services.offline_stubs import install_offline_stubs

    install_offline_stubs()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--username", default=None)
    parser.add_argument("--pdf", default=str(DEFAULT_PDF))
    parser.add_argument("--startup", default="verifield")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--_serve-offline", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=0, help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args._serve_offline:
        _serve_offline_server(args.port)
        return

    if args.offline and args.base_url:
        parser.error("--offline cannot be combined with --base-url")

    dev_user = args.username or ("dev-tester" if args.offline else "Sahith69")
    label = "OFFLINE" if args.offline else ""
    if args.offline:
        print("OFFLINE mode: LLM layers stubbed with fixtures; exercising real HTTP API and SQLite DB.")

    pdf_path = Path(args.pdf).expanduser().resolve()
    if pdf_path.exists():
        pdf_bytes = pdf_path.read_bytes()
        pdf_name = pdf_path.name
    elif args.offline:
        import io
        from pypdf import PdfWriter

        buf = io.BytesIO()
        writer = PdfWriter()
        writer.add_blank_page(width=612, height=792)
        writer.write(buf)
        pdf_bytes = buf.getvalue()
        pdf_name = "offline_resume.pdf"
    else:
        raise FileNotFoundError(f"Resume PDF not found: {pdf_path}")

    server_proc = None
    base_url = args.base_url.rstrip("/") if args.base_url else None
    if base_url is None:
        port = _free_port()
        base_url = f"http://127.0.0.1:{port}"
        if args.offline:
            cmd = [
                sys.executable,
                str(Path(__file__).resolve()),
                "--_serve-offline",
                "--port",
                str(port),
            ]
        else:
            cmd = [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ]
        server_proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        _wait_for_server(base_url)

    candidate_id = None
    try:
        with httpx.Client(base_url=base_url, timeout=60.0) as client:
            try:
                r = client.get("/health")
                _print_step("GET", "/health", r, label=label)

                r_unauth = client.get("/auth/me")
                _print_step("GET", "/auth/me (unauthenticated)", r_unauth, label=label)
                if r_unauth.status_code != 401:
                    raise AssertionError(f"Expected 401 before login, got {r_unauth.status_code}")

                r_login = client.get(f"/auth/dev-login?user={dev_user}")
                _print_step("GET", f"/auth/dev-login?user={dev_user}", r_login, label=label)
                r_login.raise_for_status()
                candidate_id = r_login.json()["candidate"]["id"]
                _assert_uuid4(candidate_id, "candidate_id")

                r_me = client.get("/auth/me")
                _print_step("GET", "/auth/me", r_me, label=label)
                r_me.raise_for_status()
                if r_me.json()["processing_notice_accepted"] or r_me.json()["data_consent"]:
                    raise AssertionError("Consent flags must not be accepted implicitly on login")

                r = client.post(
                    "/candidates",
                    json={
                        "processing_notice_accepted": True,
                        "data_consent": False,
                    },
                )
                _print_step("POST", "/candidates", r, f"notice_version={r.json().get('notice_version') if r.status_code == 201 else r.text}", label=label)
                r.raise_for_status()
                if not r.json().get("notice_version"):
                    raise AssertionError("Expected notice_version stored on consent acceptance")

                r_patch_on = client.patch(
                    f"/candidates/{candidate_id}/consent",
                    json={"data_consent": True},
                )
                _print_step("PATCH", f"/candidates/{candidate_id}/consent (opt-in)", r_patch_on, label=label)
                r_patch_on.raise_for_status()

                r_patch_off = client.patch(
                    f"/candidates/{candidate_id}/consent",
                    json={"data_consent": False},
                )
                _print_step("PATCH", f"/candidates/{candidate_id}/consent (withdraw)", r_patch_off, label=label)
                r_patch_off.raise_for_status()

                r_other = client.get("/candidates/00000000-0000-4000-8000-000000000000/analysis")
                _print_step("GET", "/candidates/<other>/analysis (ownership check)", r_other, label=label)
                if r_other.status_code != 404:
                    raise AssertionError(f"Expected 404 for unknown/unowned candidate, got {r_other.status_code}")

                r = client.post(
                    f"/candidates/{candidate_id}/analyze",
                    files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                )
                _print_step("POST", f"/candidates/{candidate_id}/analyze", r, label=label)
                r.raise_for_status()

                analysis_data = None
                for _ in range(600):
                    r = client.get(f"/candidates/{candidate_id}/analysis")
                    analysis_data = r.json()
                    status = analysis_data.get("status")
                    if status in ("done", "failed"):
                        _print_step(
                            "GET",
                            f"/candidates/{candidate_id}/analysis",
                            r,
                            f"status={status}, gate={analysis_data.get('evidence_gate_passed')}, prioritized={len(analysis_data.get('rejection_feedback', []))}, total_gaps={len(analysis_data.get('all_gaps', []))}, email_source={analysis_data.get('confirmed_email_source')}",
                            label=label,
                        )
                        break
                    time.sleep(0.5)
                else:
                    raise TimeoutError("Analysis polling timed out")

                _assert_no_founder_leak(analysis_data, "GET /analysis")
                if analysis_data.get("confirmed_email_source") != "github-verified":
                    raise AssertionError("Expected confirmed_email_source == 'github-verified'")
                if len(analysis_data.get("rejection_feedback", [])) > 5:
                    raise AssertionError("rejection_feedback exceeded 5 prioritized actions")
                if analysis_data["status"] != "done":
                    raise RuntimeError(
                        f"Analysis failed at {analysis_data.get('failing_stage')}: {analysis_data.get('error')}"
                    )

                r = client.get(f"/candidates/{candidate_id}/startups")
                _print_step(
                    "GET",
                    f"/candidates/{candidate_id}/startups",
                    r,
                    f"count={len(r.json().get('startups', []))} scored={r.json().get('scored_count')}",
                    label=label,
                )
                r.raise_for_status()
                st_payload = r.json()
                _assert_no_founder_leak(st_payload, "GET /startups")
                if "total_startups" not in st_payload or "scored_count" not in st_payload or "not_scored_count" not in st_payload:
                    raise AssertionError("GET /startups missing shortlist summary counts")
                for item in st_payload.get("startups", []):
                    if item.get("fit_status") not in ("scored", "not_scored_yet"):
                        raise AssertionError(f"Unexpected fit_status on startup item: {item!r}")

                r_det1 = client.get(f"/candidates/{candidate_id}/startups/{args.startup}")
                r_det2 = client.get(f"/candidates/{candidate_id}/startups/{args.startup}")
                _print_step("GET", f"/candidates/{candidate_id}/startups/{args.startup} (cached check)", r_det2, label=label)
                r_det1.raise_for_status()
                r_det2.raise_for_status()
                _assert_no_founder_leak(r_det1.json(), "GET /startups/{slug}")
                if not r_det1.json().get("scored") or r_det1.json().get("fit_status") != "scored":
                    raise AssertionError(f"Expected scored=True on startup detail: {r_det1.json()}")
                if not r_det2.json().get("cache_hit"):
                    raise AssertionError(f"Expected cache_hit=True on repeat startup detail open: {r_det2.json()}")

                r = client.post(
                    "/sessions",
                    json={"candidate_id": candidate_id, "startup_slug": "voltcore"},
                )
                _print_step(
                    "POST",
                    "/sessions (voltcore)",
                    r,
                    f"weak_match={r.json().get('weak_match') if r.status_code == 201 else r.text}",
                    label=label,
                )
                if r.status_code in (200, 201):
                    _assert_uuid4(r.json()["session_id"], "session_id (voltcore)")

                r = client.post(
                    "/sessions",
                    json={"candidate_id": candidate_id, "startup_slug": args.startup},
                )
                _print_step("POST", f"/sessions ({args.startup})", r, label=label)

                if r.status_code in (200, 201):
                    sess = r.json()
                    _assert_no_founder_leak(sess, "POST /sessions")
                    sess_id = sess["session_id"]
                    _assert_uuid4(sess_id, f"session_id ({args.startup})")
                    questions = sess.get("questions", [])
                    if questions:
                        answer_text = (
                            DEFAULT_ANSWER_PATH.read_text(encoding="utf-8").strip()
                            if DEFAULT_ANSWER_PATH.exists()
                            else "Implemented an idempotent SQLite outbox queue with bounded exponential backoff retries."
                        )
                        for q in questions:
                            r_ans = client.post(
                                f"/sessions/{sess_id}/answer",
                                json={"question_id": q["id"], "answer": answer_text},
                            )
                            _print_step("POST", f"/sessions/{sess_id}/answer ({q['id']})", r_ans, label=label)
                            r_ans.raise_for_status()

                            r_fu = client.post(
                                f"/sessions/{sess_id}/followup",
                                json={"question_id": q["id"], "answer": answer_text},
                            )
                            _print_step("POST", f"/sessions/{sess_id}/followup ({q['id']})", r_fu, label=label)
                            r_fu.raise_for_status()

                        r_res = client.get(f"/sessions/{sess_id}/result")
                        _print_step(
                            "GET",
                            f"/sessions/{sess_id}/result",
                            r_res,
                            f"total={r_res.json().get('total')}, passed={r_res.json().get('passed')}",
                            label=label,
                        )
                        _assert_no_founder_leak(r_res.json(), "GET /result")

                        r_unl = client.post(f"/sessions/{sess_id}/unlock")
                        _print_step(
                            "POST",
                            f"/sessions/{sess_id}/unlock",
                            r_unl,
                            f"unlocked={r_unl.json().get('unlocked') if r_unl.status_code == 200 else r_unl.text}",
                            label=label,
                        )
                        if args.offline and r_unl.status_code != 200:
                            raise AssertionError(f"Expected 200 on OFFLINE unlock, got {r_unl.status_code}: {r_unl.text}")

                r_logout = client.post("/auth/logout")
                _print_step("POST", "/auth/logout", r_logout, label=label)
                r_logout.raise_for_status()

                r_after_out = client.get("/auth/me")
                _print_step("GET", "/auth/me (after logout)", r_after_out, label=label)
                if r_after_out.status_code != 401:
                    raise AssertionError(f"Expected 401 after logout, got {r_after_out.status_code}")

                r_relogin = client.get(f"/auth/dev-login?user={dev_user}")
                _print_step("GET", f"/auth/dev-login?user={dev_user} (for cleanup)", r_relogin, label=label)
                r_relogin.raise_for_status()

                r_del = client.delete(f"/candidates/{candidate_id}")
                _print_step("DELETE", f"/candidates/{candidate_id}", r_del, label=label)
                r_del.raise_for_status()

                r_gone = client.get("/auth/me")
                _print_step("GET", "/auth/me (after delete)", r_gone, label=label)
                if r_gone.status_code != 401:
                    raise AssertionError(f"Expected 401 after delete, got {r_gone.status_code}")
                candidate_id = None

                if args.offline:
                    print("\n--- OFFLINE DISPUTE FLOW A: min_accepted_disputes=2 + regenerate + >= 0.85 unlock ---")
                    dispute_cand_id = None
                    try:
                        r_dp_login = client.get("/auth/dev-login?user=dev-dispute-pass")
                        _print_step("GET", "/auth/dev-login?user=dev-dispute-pass", r_dp_login, label=label)
                        r_dp_login.raise_for_status()
                        dispute_cand_id = r_dp_login.json()["candidate"]["id"]

                        r_dp_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_dp_cand, label=label)
                        r_dp_cand.raise_for_status()

                        r_dp_an = client.post(
                            f"/candidates/{dispute_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{dispute_cand_id}/analyze", r_dp_an, label=label)
                        r_dp_an.raise_for_status()

                        dp_an = None
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{dispute_cand_id}/analysis")
                            dp_an = r_get.json()
                            if dp_an.get("status") in ("done", "failed"):
                                _print_step(
                                    "GET",
                                    f"/candidates/{dispute_cand_id}/analysis (repo gate fail)",
                                    r_get,
                                    f"gate={dp_an.get('evidence_gate_passed')}, gate_via_dispute={dp_an.get('gate_via_dispute')}",
                                    label=label,
                                )
                                break
                            time.sleep(0.25)
                        if dp_an is None or dp_an.get("evidence_gate_passed") is not False:
                            raise AssertionError("Expected repo evidence_gate_passed=False in dispute flow")

                        r_dp1 = client.post(
                            f"/candidates/{dispute_cand_id}/disputes",
                            json={
                                "project_name": "VaultLedger",
                                "category": "PRIVATE_REPO",
                                "explanation": (
                                    "VaultLedger was built as an internal distributed WAL service before company separation; "
                                    "we used fsync group-commit batching, idempotent sequence tokens, and snapshot compaction "
                                    "with bounded write queues to recover cleanly after crashes."
                                ),
                                "links": [],
                            },
                        )
                        _print_step("POST", f"/candidates/{dispute_cand_id}/disputes (PRIVATE_REPO #1)", r_dp1, label=label)
                        r_dp1.raise_for_status()
                        dp1_id = r_dp1.json()["id"]

                        strong_dp_answer = (
                            "We batched fsync writes into 10ms WAL windows to balance p99 commit latency against "
                            "SSD write amplification, assigned monotonic idempotency keys per partition, and bounded "
                            "in-flight queues with explicit backpressure errors on disk stall."
                        )
                        r_dp1_ans = client.post(
                            f"/candidates/{dispute_cand_id}/disputes/{dp1_id}/answer",
                            json={"answer": strong_dp_answer},
                        )
                        _print_step(
                            "POST",
                            f"/candidates/{dispute_cand_id}/disputes/{dp1_id}/answer",
                            r_dp1_ans,
                            f"status={r_dp1_ans.json().get('status')}, score={r_dp1_ans.json().get('followup_score')}, gate_via_dispute={r_dp1_ans.json().get('gate_via_dispute')}",
                            label=label,
                        )
                        r_dp1_ans.raise_for_status()
                        if r_dp1_ans.json().get("status") != "accepted" or r_dp1_ans.json().get("gate_via_dispute"):
                            raise AssertionError("Expected 1st dispute accepted but gate_via_dispute=False (min_accepted_disputes=2)")

                        r_dp1_dup = client.post(
                            f"/candidates/{dispute_cand_id}/disputes/{dp1_id}/answer",
                            json={"answer": strong_dp_answer},
                        )
                        _print_step("POST", f"/candidates/{dispute_cand_id}/disputes/{dp1_id}/answer (repeat)", r_dp1_dup, label=label)
                        if r_dp1_dup.status_code != 429:
                            raise AssertionError(f"Expected 429 on second answer attempt without regeneration, got {r_dp1_dup.status_code}")

                        r_dp2 = client.post(
                            f"/candidates/{dispute_cand_id}/disputes",
                            json={
                                "project_name": "ClientCore",
                                "category": "CLIENT_WORK",
                                "explanation": (
                                    "ClientCore was built under strict mutual NDA for an enterprise fintech settlement platform. "
                                    "The code lives in the client air-gapped repository using idempotent event sourcing, "
                                    "outbox transactional publishing, and dead-letter replay isolation."
                                ),
                                "links": [],
                            },
                        )
                        _print_step("POST", f"/candidates/{dispute_cand_id}/disputes (CLIENT_WORK #2)", r_dp2, label=label)
                        r_dp2.raise_for_status()
                        dp2_id = r_dp2.json()["id"]
                        orig_q2 = r_dp2.json()["followup_question"]

                        r_dp2_weak = client.post(
                            f"/candidates/{dispute_cand_id}/disputes/{dp2_id}/answer",
                            json={"answer": "WEAK_GENERIC_ANSWER Services talk via APIs and retries handle reliability."},
                        )
                        _print_step("POST", f"/candidates/{dispute_cand_id}/disputes/{dp2_id}/answer (weak)", r_dp2_weak, label=label)
                        r_dp2_weak.raise_for_status()
                        if r_dp2_weak.json().get("status") != "rejected":
                            raise AssertionError("Expected weak answer on 2nd dispute rejected")

                        r_dp2_regen = client.post(f"/candidates/{dispute_cand_id}/disputes/{dp2_id}/regenerate")
                        _print_step(
                            "POST",
                            f"/candidates/{dispute_cand_id}/disputes/{dp2_id}/regenerate",
                            r_dp2_regen,
                            f"regen_count={r_dp2_regen.json().get('regeneration_count')}",
                            label=label,
                        )
                        r_dp2_regen.raise_for_status()
                        if r_dp2_regen.json().get("followup_question") == orig_q2 or r_dp2_regen.json().get("regeneration_count") != 1:
                            raise AssertionError("Expected newly generated follow-up question on regenerate")

                        r_dp2_strong = client.post(
                            f"/candidates/{dispute_cand_id}/disputes/{dp2_id}/answer",
                            json={"answer": strong_dp_answer},
                        )
                        _print_step(
                            "POST",
                            f"/candidates/{dispute_cand_id}/disputes/{dp2_id}/answer (after regen)",
                            r_dp2_strong,
                            f"status={r_dp2_strong.json().get('status')}, gate_via_dispute={r_dp2_strong.json().get('gate_via_dispute')}",
                            label=label,
                        )
                        r_dp2_strong.raise_for_status()
                        if not r_dp2_strong.json().get("gate_via_dispute"):
                            raise AssertionError("Expected gate_via_dispute=True after 2 accepted disputes")

                        r_dp_alt = client.post(
                            f"/candidates/{dispute_cand_id}/disputes",
                            json={
                                "project_name": "EdgeSync",
                                "category": "DIFFERENT_ACCOUNT",
                                "explanation": (
                                    "Early prototype commits on EdgeSync were authored from my workstation git email "
                                    "before configuring my primary account identity; the sync engine still relies on "
                                    "deterministic SQLite outbox batching and backoff retry scheduling."
                                ),
                                "claimed_emails": ["alt-builder@dev.invalid"],
                            },
                        )
                        _print_step("POST", f"/candidates/{dispute_cand_id}/disputes (DIFFERENT_ACCOUNT #3)", r_dp_alt, label=label)
                        r_dp_alt.raise_for_status()

                        r_dp_list = client.get(f"/candidates/{dispute_cand_id}/disputes")
                        _print_step("GET", f"/candidates/{dispute_cand_id}/disputes", r_dp_list, f"count={r_dp_list.json().get('count')}, accepted={r_dp_list.json().get('accepted_count')}", label=label)
                        r_dp_list.raise_for_status()

                        r_dp_sess = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step(
                            "POST",
                            f"/sessions ({args.startup}, dispute gate)",
                            r_dp_sess,
                            f"used_dispute={r_dp_sess.json().get('used_dispute')}, required_score={r_dp_sess.json().get('required_score')}",
                            label=label,
                        )
                        r_dp_sess.raise_for_status()
                        dp_sid = r_dp_sess.json()["session_id"]
                        for q in r_dp_sess.json().get("questions", []):
                            r_a = client.post(
                                f"/sessions/{dp_sid}/answer",
                                json={"question_id": q["id"], "answer": "Implemented an idempotent SQLite outbox queue with bounded exponential backoff retries."},
                            )
                            _print_step("POST", f"/sessions/{dp_sid}/answer ({q['id']})", r_a, label=label)
                            r_a.raise_for_status()
                            r_f = client.post(
                                f"/sessions/{dp_sid}/followup",
                                json={"question_id": q["id"], "answer": "Bounded backoff retries prevent cascade failures during reconnect storms."},
                            )
                            _print_step("POST", f"/sessions/{dp_sid}/followup ({q['id']})", r_f, label=label)
                            r_f.raise_for_status()

                        r_dp_res = client.get(f"/sessions/{dp_sid}/result")
                        _print_step(
                            "GET",
                            f"/sessions/{dp_sid}/result",
                            r_dp_res,
                            f"total={r_dp_res.json().get('total')}, passed={r_dp_res.json().get('passed')}, required={r_dp_res.json().get('required_score')}",
                            label=label,
                        )
                        r_dp_res.raise_for_status()

                        r_dp_unl = client.post(f"/sessions/{dp_sid}/unlock")
                        _print_step(
                            "POST",
                            f"/sessions/{dp_sid}/unlock (labeled dispute)",
                            r_dp_unl,
                            f"gate_path={r_dp_unl.json().get('gate_path')}, disputed_label={r_dp_unl.json().get('disputed_projects', [{}])[0].get('label')}",
                            label=label,
                        )
                        r_dp_unl.raise_for_status()
                        unl_j = r_dp_unl.json()
                        if unl_j.get("gate_path") != "dispute" or not unl_j.get("used_dispute"):
                            raise AssertionError("Expected gate_path='dispute' and used_dispute=True on disputed unlock")
                        if not any(d.get("label") == "self-reported, not verified by public code" for d in unl_j.get("disputed_projects", [])):
                            raise AssertionError("Missing required self-reported label on unlock disputed_projects")
                        if unl_j.get("email_attribution", {}).get("labels", {}).get("alt-builder@dev.invalid") != "candidate-confirmed":
                            raise AssertionError("Expected claimed email labeled 'candidate-confirmed'")
                    finally:
                        if dispute_cand_id is not None:
                            r_del_dp = client.delete(f"/candidates/{dispute_cand_id}")
                            _print_step("DELETE", f"/candidates/{dispute_cand_id}", r_del_dp, label=label)

                    print("\n--- OFFLINE DISPUTE FLOW B: weak dispute + max 2 regenerations cap -> gate stays closed (403 unlock) ---")
                    weak_cand_id = None
                    try:
                        r_wk_login = client.get("/auth/dev-login?user=dev-dispute-weak")
                        _print_step("GET", "/auth/dev-login?user=dev-dispute-weak", r_wk_login, label=label)
                        r_wk_login.raise_for_status()
                        weak_cand_id = r_wk_login.json()["candidate"]["id"]

                        r_wk_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_wk_cand, label=label)
                        r_wk_cand.raise_for_status()

                        r_wk_an = client.post(
                            f"/candidates/{weak_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{weak_cand_id}/analyze", r_wk_an, label=label)
                        r_wk_an.raise_for_status()
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{weak_cand_id}/analysis")
                            if r_get.json().get("status") in ("done", "failed"):
                                _print_step("GET", f"/candidates/{weak_cand_id}/analysis", r_get, f"gate={r_get.json().get('evidence_gate_passed')}", label=label)
                                break
                            time.sleep(0.25)

                        r_wk_dp = client.post(
                            f"/candidates/{weak_cand_id}/disputes",
                            json={
                                "project_name": "VaultLedger",
                                "category": "PRIVATE_REPO",
                                "explanation": (
                                    "VaultLedger is a private internal storage layer built for high availability and durability. "
                                    "The source repository is not open to public access due to internal security constraints "
                                    "and organization policy around private infrastructure tooling."
                                ),
                            },
                        )
                        _print_step("POST", f"/candidates/{weak_cand_id}/disputes", r_wk_dp, label=label)
                        r_wk_dp.raise_for_status()
                        wk_did = r_wk_dp.json()["id"]

                        for attempt_idx in range(3):
                            r_wk_ans = client.post(
                                f"/candidates/{weak_cand_id}/disputes/{wk_did}/answer",
                                json={"answer": f"WEAK_GENERIC_ANSWER attempt {attempt_idx} replication and logging."},
                            )
                            _print_step(
                                "POST",
                                f"/candidates/{weak_cand_id}/disputes/{wk_did}/answer (weak #{attempt_idx + 1})",
                                r_wk_ans,
                                f"status={r_wk_ans.json().get('status')}",
                                label=label,
                            )
                            r_wk_ans.raise_for_status()
                            if attempt_idx < 2:
                                r_reg = client.post(f"/candidates/{weak_cand_id}/disputes/{wk_did}/regenerate")
                                _print_step("POST", f"/candidates/{weak_cand_id}/disputes/{wk_did}/regenerate (#{attempt_idx + 1})", r_reg, label=label)
                                r_reg.raise_for_status()

                        r_reg_over = client.post(f"/candidates/{weak_cand_id}/disputes/{wk_did}/regenerate")
                        _print_step("POST", f"/candidates/{weak_cand_id}/disputes/{wk_did}/regenerate (#3 over cap)", r_reg_over, label=label)
                        if r_reg_over.status_code != 429:
                            raise AssertionError(f"Expected 429 on 3rd dispute regeneration, got {r_reg_over.status_code}")

                        r_wk_sess = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step("POST", f"/sessions ({args.startup})", r_wk_sess, label=label)
                        r_wk_sess.raise_for_status()
                        wk_sid = r_wk_sess.json()["session_id"]
                        first_q = r_wk_sess.json()["questions"][0]
                        r_wk_qa = client.post(
                            f"/sessions/{wk_sid}/answer",
                            json={"question_id": first_q["id"], "answer": "Implemented an idempotent SQLite outbox queue with bounded exponential backoff retries."},
                        )
                        _print_step("POST", f"/sessions/{wk_sid}/answer ({first_q['id']})", r_wk_qa, label=label)

                        r_wk_unl = client.post(f"/sessions/{wk_sid}/unlock")
                        _print_step("POST", f"/sessions/{wk_sid}/unlock (gate closed)", r_wk_unl, label=label)
                        if r_wk_unl.status_code != 403:
                            raise AssertionError(f"Expected 403 when gate stays closed, got {r_wk_unl.status_code}")
                    finally:
                        if weak_cand_id is not None:
                            r_del_wk = client.delete(f"/candidates/{weak_cand_id}")
                            _print_step("DELETE", f"/candidates/{weak_cand_id}", r_del_wk, label=label)

                    print("\n--- OFFLINE INTEGRITY FLOW (a)+(b): foreign repo not_owned + DIFFERENT_ACCOUNT claiming owner email ---")
                    foreign_cand_id = None
                    try:
                        r_fg_login = client.get("/auth/dev-login?user=dev-foreign-repo")
                        _print_step("GET", "/auth/dev-login?user=dev-foreign-repo", r_fg_login, label=label)
                        r_fg_login.raise_for_status()
                        foreign_cand_id = r_fg_login.json()["candidate"]["id"]

                        r_fg_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_fg_cand, label=label)
                        r_fg_cand.raise_for_status()

                        r_fg_an = client.post(
                            f"/candidates/{foreign_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{foreign_cand_id}/analyze", r_fg_an, label=label)
                        r_fg_an.raise_for_status()

                        fg_an = None
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{foreign_cand_id}/analysis")
                            fg_an = r_get.json()
                            if fg_an.get("status") in ("done", "failed"):
                                _print_step(
                                    "GET",
                                    f"/candidates/{foreign_cand_id}/analysis (foreign repo)",
                                    r_get,
                                    f"gate={fg_an.get('evidence_gate_passed')}, gate_via_dispute={fg_an.get('gate_via_dispute')}",
                                    label=label,
                                )
                                break
                            time.sleep(0.25)

                        if fg_an is None or fg_an.get("evidence_gate_passed") is not False:
                            raise AssertionError("Expected foreign-owned repo to NOT open evidence_gate_passed")
                        fg_results = fg_an.get("evidence_report", {}).get("results", [])
                        hq_claims = [c for c in fg_results if c.get("project_name") == "HyperQueue"]
                        if (
                            not hq_claims
                            or not hq_claims[0].get("not_owned")
                            or hq_claims[0].get("verdict") != "MODERATE"
                            or hq_claims[0].get("verdict_cap") != "MODERATE"
                            or hq_claims[0].get("contribution_label") != "contribution to someone else's repo"
                            or "not_owned" not in hq_claims[0].get("signals", [])
                            or "contribution to someone else's repo" not in hq_claims[0].get("signals", [])
                        ):
                            raise AssertionError(f"Expected HyperQueue claim capped/labeled/not_owned, got {hq_claims}")
                        expected_msg = "This repo is not under your account. Link your own repo, or show your contribution."
                        fb_texts = [g.get("how_to_fix", "") for g in fg_an.get("rejection_feedback", [])]
                        if not any(expected_msg in txt and "15%" in txt and "MODERATE" in txt for txt in fb_texts):
                            raise AssertionError(f"Missing required foreign-repo rejection feedback with share & cap in {fg_an.get('rejection_feedback')}")

                        r_fg_diff = client.post(
                            f"/candidates/{foreign_cand_id}/disputes",
                            json={
                                "project_name": "HyperQueue",
                                "category": "DIFFERENT_ACCOUNT",
                                "explanation": (
                                    "Submitting a DIFFERENT_ACCOUNT dispute claiming commits on another owner's public repository "
                                    "under other-dev@external.invalid must not apply candidate_confirmed_emails to non-owned repos "
                                    "and must leave the evidence gate and dispute gate completely closed."
                                ),
                                "claimed_emails": ["other-dev@external.invalid"],
                            },
                        )
                        _print_step("POST", f"/candidates/{foreign_cand_id}/disputes (DIFFERENT_ACCOUNT other owner email)", r_fg_diff, label=label)
                        r_fg_diff.raise_for_status()

                        fg_an_after = client.get(f"/candidates/{foreign_cand_id}/analysis").json()
                        _print_step(
                            "GET",
                            f"/candidates/{foreign_cand_id}/analysis (after foreign email claim)",
                            r_get,
                            f"gate={fg_an_after.get('evidence_gate_passed')}, gate_via_dispute={fg_an_after.get('gate_via_dispute')}, foreign_commits={fg_an_after.get('email_attribution', {}).get('commits_by_repo', {}).get('other-dev/hyperqueue')}",
                            label=label,
                        )
                        if fg_an_after.get("evidence_gate_passed") or fg_an_after.get("gate_via_dispute"):
                            raise AssertionError("Claiming another repo owner's email must not open either gate")
                        if fg_an_after.get("email_attribution", {}).get("labels", {}).get("other-dev@external.invalid") != "candidate-confirmed":
                            raise AssertionError("Claimed email must be labeled 'candidate-confirmed'")
                        if "other-dev/hyperqueue" in fg_an_after.get("email_attribution", {}).get("commits_by_repo", {}):
                            raise AssertionError("candidate_confirmed_emails must have zero effect on non-owned repos")

                        r_fg_sess = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step("POST", f"/sessions ({args.startup})", r_fg_sess, label=label)
                        r_fg_sess.raise_for_status()
                        fg_sid = r_fg_sess.json()["session_id"]
                        r_fg_qa = client.post(
                            f"/sessions/{fg_sid}/answer",
                            json={"question_id": r_fg_sess.json()["questions"][0]["id"], "answer": "Implemented an idempotent SQLite outbox queue with bounded exponential backoff retries."},
                        )
                        _print_step("POST", f"/sessions/{fg_sid}/answer", r_fg_qa, label=label)
                        r_fg_unl = client.post(f"/sessions/{fg_sid}/unlock")
                        _print_step("POST", f"/sessions/{fg_sid}/unlock (foreign gate closed)", r_fg_unl, label=label)
                        if r_fg_unl.status_code != 403:
                            raise AssertionError(f"Expected 403 unlock refusal with foreign repo only, got {r_fg_unl.status_code}")
                    finally:
                        if foreign_cand_id is not None:
                            r_del_fg = client.delete(f"/candidates/{foreign_cand_id}")
                            _print_step("DELETE", f"/candidates/{foreign_cand_id}", r_del_fg, label=label)

                    print("\n--- OFFLINE INTEGRITY FLOW (c): filter-gated direct Knock (403 weak match, 200 eligible, idempotent repeat) + question regen ---")
                    cap_cand_id = None
                    try:
                        r_cap_login = client.get("/auth/dev-login?user=dev-attempt-cap")
                        _print_step("GET", "/auth/dev-login?user=dev-attempt-cap", r_cap_login, label=label)
                        r_cap_login.raise_for_status()
                        cap_cand_id = r_cap_login.json()["candidate"]["id"]

                        r_cap_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_cap_cand, label=label)
                        r_cap_cand.raise_for_status()

                        r_cap_an = client.post(
                            f"/candidates/{cap_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{cap_cand_id}/analyze", r_cap_an, label=label)
                        r_cap_an.raise_for_status()
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{cap_cand_id}/analysis")
                            if r_get.json().get("status") in ("done", "failed"):
                                _print_step("GET", f"/candidates/{cap_cand_id}/analysis", r_get, f"gate={r_get.json().get('evidence_gate_passed')}", label=label)
                                break
                            time.sleep(0.25)

                        r_filt = client.get(f"/candidates/{cap_cand_id}/startups?eligible_only=true&stage=Seed")
                        _print_step("GET", f"/candidates/{cap_cand_id}/startups?eligible_only=true&stage=Seed", r_filt, label=label)
                        r_filt.raise_for_status()
                        if "filter_options" not in r_filt.json():
                            raise AssertionError("Expected filter_options on GET /startups")

                        r_weak_kn = client.post(f"/candidates/{cap_cand_id}/startups/voltcore/knock", json={})
                        _print_step("POST", f"/candidates/{cap_cand_id}/startups/voltcore/knock (weak match -> 403)", r_weak_kn, label=label)
                        if r_weak_kn.status_code != 403:
                            raise AssertionError(f"Expected 403 rejecting weak-match direct Knock, got {r_weak_kn.status_code}")

                        r_ok_kn = client.post(
                            f"/candidates/{cap_cand_id}/startups/{args.startup}/knock",
                            json={"custom_note": "Interested in ONNX runtime latency optimization."},
                        )
                        _print_step("POST", f"/candidates/{cap_cand_id}/startups/{args.startup}/knock", r_ok_kn, label=label)
                        r_ok_kn.raise_for_status()
                        kn_data = r_ok_kn.json()
                        if not kn_data.get("unlocked") or not kn_data.get("founder_inbox_preview"):
                            raise AssertionError("Expected unlocked=True and founder_inbox_preview on direct Knock")

                        r_rep_kn = client.post(f"/candidates/{cap_cand_id}/startups/{args.startup}/knock", json={})
                        _print_step("POST", f"/candidates/{cap_cand_id}/startups/{args.startup}/knock (repeat idempotent)", r_rep_kn, label=label)
                        r_rep_kn.raise_for_status()
                        if not r_rep_kn.json().get("already_unlocked"):
                            raise AssertionError("Expected already_unlocked=True on repeat Knock")

                        r_s1 = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step("POST", f"/sessions ({args.startup} attempt #1)", r_s1, f"attempt={r_s1.json().get('attempt_number')}", label=label)
                        r_s1.raise_for_status()
                        q1_attempt1 = r_s1.json()["questions"][0]["text"]

                        r_s2 = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step("POST", f"/sessions ({args.startup} attempt #2 without cooldown)", r_s2, f"attempt={r_s2.json().get('attempt_number')}", label=label)
                        r_s2.raise_for_status()
                        q1_attempt2 = r_s2.json()["questions"][0]["text"]
                        if q1_attempt2 == q1_attempt1:
                            raise AssertionError("Expected regenerated questions on session attempt #2")
                    finally:
                        if cap_cand_id is not None:
                            r_del_cap = client.delete(f"/candidates/{cap_cand_id}")
                            _print_step("DELETE", f"/candidates/{cap_cand_id}", r_del_cap, label=label)

                    print("\n--- OFFLINE INTEGRITY FLOW (d): 5 commits out of 2,000 must not qualify (< 15% share) ---")
                    share_fail_cand_id = None
                    try:
                        r_sf_login = client.get("/auth/dev-login?user=dev-foreign-share-fail")
                        _print_step("GET", "/auth/dev-login?user=dev-foreign-share-fail", r_sf_login, label=label)
                        r_sf_login.raise_for_status()
                        share_fail_cand_id = r_sf_login.json()["candidate"]["id"]

                        r_sf_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_sf_cand, label=label)
                        r_sf_cand.raise_for_status()

                        r_sf_an = client.post(
                            f"/candidates/{share_fail_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{share_fail_cand_id}/analyze", r_sf_an, label=label)
                        r_sf_an.raise_for_status()

                        sf_an = None
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{share_fail_cand_id}/analysis")
                            sf_an = r_get.json()
                            if sf_an.get("status") in ("done", "failed"):
                                _print_step(
                                    "GET",
                                    f"/candidates/{share_fail_cand_id}/analysis (5/2000 commits)",
                                    r_get,
                                    f"gate={sf_an.get('evidence_gate_passed')}",
                                    label=label,
                                )
                                break
                            time.sleep(0.25)

                        if sf_an is None or sf_an.get("evidence_gate_passed") is not False:
                            raise AssertionError("Expected 5/2000 commits (0.25% share) to NOT qualify for evidence_gate_passed")
                        sf_projects = sf_an.get("evidence_report", {}).get("projects", [])
                        sf_hq_proj = next((p for p in sf_projects if p.get("project_name") == "HyperQueue"), None)
                        if (
                            sf_hq_proj is None
                            or not sf_hq_proj.get("not_owned")
                            or sf_hq_proj.get("evidenced") is not False
                            or sf_hq_proj.get("github_linked_commit_count") != 5
                            or sf_hq_proj.get("total_commit_count") != 2000
                            or sf_hq_proj.get("commit_share") != 0.0025
                            or sf_hq_proj.get("verdict_cap") != "MODERATE"
                            or sf_hq_proj.get("contribution_label") != "contribution to someone else's repo"
                        ):
                            raise AssertionError(f"Expected 5/2000 project metadata with share & MODERATE cap, got {sf_hq_proj}")
                        sf_results = sf_an.get("evidence_report", {}).get("results", [])
                        sf_hq_claim = next((c for c in sf_results if c.get("project_name") == "HyperQueue"), None)
                        if (
                            sf_hq_claim is None
                            or sf_hq_claim.get("verdict") != "MODERATE"
                            or sf_hq_claim.get("capped_from") != "STRONG"
                            or sf_hq_claim.get("verdict_cap") != "MODERATE"
                            or sf_hq_claim.get("contribution_label") != "contribution to someone else's repo"
                            or sf_hq_claim.get("commit_share") != 0.0025
                            or not sf_hq_claim.get("not_owned")
                        ):
                            raise AssertionError(f"Expected HyperQueue claim capped/labeled/not_owned, got {sf_hq_claim}")
                        sf_fbs = [g.get("how_to_fix", "") for g in sf_an.get("rejection_feedback", [])]
                        if not any("5/2,000" in txt and "0.25%" in txt and "15%" in txt and "MODERATE" in txt for txt in sf_fbs):
                            raise AssertionError(f"Expected 5/2,000 share & cap explanation in rejection_feedback, got {sf_an.get('rejection_feedback')}")

                        r_sf_sess = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step("POST", f"/sessions ({args.startup})", r_sf_sess, label=label)
                        r_sf_sess.raise_for_status()
                        sf_sid = r_sf_sess.json()["session_id"]
                        r_sf_qa = client.post(
                            f"/sessions/{sf_sid}/answer",
                            json={"question_id": r_sf_sess.json()["questions"][0]["id"], "answer": "Implemented an idempotent SQLite outbox queue with bounded exponential backoff retries."},
                        )
                        _print_step("POST", f"/sessions/{sf_sid}/answer", r_sf_qa, label=label)
                        r_sf_unl = client.post(f"/sessions/{sf_sid}/unlock")
                        _print_step("POST", f"/sessions/{sf_sid}/unlock (5/2000 gate closed)", r_sf_unl, label=label)
                        if r_sf_unl.status_code != 403:
                            raise AssertionError(f"Expected 403 unlock refusal for 5/2000 foreign commits, got {r_sf_unl.status_code}")
                    finally:
                        if share_fail_cand_id is not None:
                            r_del_sf = client.delete(f"/candidates/{share_fail_cand_id}")
                            _print_step("DELETE", f"/candidates/{share_fail_cand_id}", r_del_sf, label=label)

                    print("\n--- OFFLINE INTEGRITY FLOW (e): qualifying non-owned repo (10/40 = 25%) opens gate but claims stay capped at MODERATE ---")
                    qual_cand_id = None
                    try:
                        r_ql_login = client.get("/auth/dev-login?user=dev-foreign-qualify")
                        _print_step("GET", "/auth/dev-login?user=dev-foreign-qualify", r_ql_login, label=label)
                        r_ql_login.raise_for_status()
                        qual_cand_id = r_ql_login.json()["candidate"]["id"]

                        r_ql_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_ql_cand, label=label)
                        r_ql_cand.raise_for_status()

                        r_ql_an = client.post(
                            f"/candidates/{qual_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{qual_cand_id}/analyze", r_ql_an, label=label)
                        r_ql_an.raise_for_status()

                        ql_an = None
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{qual_cand_id}/analysis")
                            ql_an = r_get.json()
                            if ql_an.get("status") in ("done", "failed"):
                                _print_step(
                                    "GET",
                                    f"/candidates/{qual_cand_id}/analysis (10/40 qualifying)",
                                    r_get,
                                    f"gate={ql_an.get('evidence_gate_passed')}",
                                    label=label,
                                )
                                break
                            time.sleep(0.25)

                        if ql_an is None or ql_an.get("evidence_gate_passed") is not True:
                            raise AssertionError("Expected 10/40 commits (25% share) to qualify for evidence_gate_passed")
                        ql_projects = ql_an.get("evidence_report", {}).get("projects", [])
                        ql_hq_proj = next((p for p in ql_projects if p.get("project_name") == "HyperQueue"), None)
                        if (
                            ql_hq_proj is None
                            or ql_hq_proj.get("not_owned") is not False
                            or ql_hq_proj.get("evidenced") is not True
                            or ql_hq_proj.get("commit_share") != 0.25
                            or ql_hq_proj.get("verdict_cap") != "MODERATE"
                            or ql_hq_proj.get("contribution_label") != "contribution to someone else's repo"
                            or ql_hq_proj.get("counts", {}).get("STRONG") != 0
                            or ql_hq_proj.get("counts", {}).get("MODERATE") != 1
                        ):
                            raise AssertionError(f"Expected qualifying foreign project capped & labeled, got {ql_hq_proj}")
                        ql_results = ql_an.get("evidence_report", {}).get("results", [])
                        ql_hq_claim = next((c for c in ql_results if c.get("project_name") == "HyperQueue"), None)
                        if (
                            ql_hq_claim is None
                            or ql_hq_claim.get("verdict") != "MODERATE"
                            or ql_hq_claim.get("capped_from") != "STRONG"
                            or ql_hq_claim.get("verdict_cap") != "MODERATE"
                            or ql_hq_claim.get("contribution_label") != "contribution to someone else's repo"
                            or "contribution to someone else's repo" not in ql_hq_claim.get("signals", [])
                        ):
                            raise AssertionError(f"Expected qualifying foreign claim capped at MODERATE & labeled, got {ql_hq_claim}")

                        r_ql_sess = client.post("/sessions", json={"startup_slug": args.startup})
                        _print_step("POST", f"/sessions ({args.startup})", r_ql_sess, label=label)
                        r_ql_sess.raise_for_status()
                        ql_sid = r_ql_sess.json()["session_id"]
                        for q in r_ql_sess.json()["questions"]:
                            ans_text = "Implemented idempotent outbox replay using sequence numbers, bounded backoff, and durable checkpoints."
                            r_qa = client.post(f"/sessions/{ql_sid}/answer", json={"question_id": q["id"], "answer": ans_text})
                            r_qa.raise_for_status()
                            r_fu = client.post(f"/sessions/{ql_sid}/followup", json={"question_id": q["id"], "answer": "Replaying from last acked sequence preserves idempotency without duplicating writes."})
                            r_fu.raise_for_status()
                        r_ql_unl = client.post(f"/sessions/{ql_sid}/unlock")
                        _print_step("POST", f"/sessions/{ql_sid}/unlock (qualifying foreign)", r_ql_unl, f"unlocked={r_ql_unl.json().get('unlocked')}", label=label)
                        r_ql_unl.raise_for_status()
                    finally:
                        if qual_cand_id is not None:
                            r_del_ql = client.delete(f"/candidates/{qual_cand_id}")
                            _print_step("DELETE", f"/candidates/{qual_cand_id}", r_del_ql, label=label)

                    print("\n--- OFFLINE DOMAIN FLOW (a)+(b)+(c): in-domain preference, empty domain, and candidate-corrected tag ---")
                    dom_cand_id = None
                    try:
                        r_dm_login = client.get("/auth/dev-login?user=dev-domain-tester")
                        _print_step("GET", "/auth/dev-login?user=dev-domain-tester", r_dm_login, label=label)
                        r_dm_login.raise_for_status()
                        dom_cand_id = r_dm_login.json()["candidate"]["id"]

                        r_dm_cand = client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        )
                        _print_step("POST", "/candidates", r_dm_cand, label=label)
                        r_dm_cand.raise_for_status()

                        r_dm_an = client.post(
                            f"/candidates/{dom_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        )
                        _print_step("POST", f"/candidates/{dom_cand_id}/analyze", r_dm_an, label=label)
                        r_dm_an.raise_for_status()

                        dm_an_base = None
                        for _ in range(120):
                            r_get = client.get(f"/candidates/{dom_cand_id}/analysis")
                            dm_an_base = r_get.json()
                            if dm_an_base.get("status") in ("done", "failed"):
                                _print_step(
                                    "GET",
                                    f"/candidates/{dom_cand_id}/analysis (base domain tags)",
                                    r_get,
                                    f"gate={dm_an_base.get('evidence_gate_passed')}, tags={len(dm_an_base.get('project_domains', []))}",
                                    label=label,
                                )
                                break
                            time.sleep(0.25)
                        if dm_an_base is None or dm_an_base.get("status") != "done":
                            raise AssertionError("Domain flow analysis did not finish cleanly")
                        base_verdicts = [
                            (r.get("project_name"), r.get("claim_text"), r.get("verdict"))
                            for r in dm_an_base.get("evidence_report", {}).get("results", [])
                        ]
                        base_tags = {
                            p["project_name"]: p for p in dm_an_base.get("project_domains", [])
                        }
                        if (
                            base_tags.get("EdgeSync", {}).get("source") != "llm-tagged"
                            or base_tags.get("QueueCraft", {}).get("source") != "llm-tagged"
                        ):
                            raise AssertionError(f"Expected initial tags labeled 'llm-tagged', got {base_tags}")

                        # Reject unknown domain slug cleanly
                        r_bad_int = client.put(
                            f"/candidates/{dom_cand_id}/interests",
                            json={"interest_domains": ["unknown-domain-slug"]},
                        )
                        _print_step("PUT", f"/candidates/{dom_cand_id}/interests (invalid slug)", r_bad_int, label=label)
                        if r_bad_int.status_code != 422:
                            raise AssertionError(f"Expected 422 for unknown domain slug, got {r_bad_int.status_code}")

                        # (a) Candidate with in-domain project: select local-first-dev-infra
                        r_int_in = client.put(
                            f"/candidates/{dom_cand_id}/interests",
                            json={"interest_domains": ["local-first-dev-infra"]},
                        )
                        _print_step(
                            "PUT",
                            f"/candidates/{dom_cand_id}/interests (local-first-dev-infra)",
                            r_int_in,
                            f"in_domain_verified={r_int_in.json().get('in_domain_summary', {}).get('in_domain_verified_projects')}",
                            label=label,
                        )
                        r_int_in.raise_for_status()
                        if r_int_in.json().get("in_domain_summary", {}).get("in_domain_verified_projects") != 1:
                            raise AssertionError(f"Expected 1 in-domain verified project (EdgeSync), got {r_int_in.json()}")

                        r_st_in = client.get(f"/candidates/{dom_cand_id}/startups")
                        _print_step("GET", f"/candidates/{dom_cand_id}/startups (boosted hyperbase)", r_st_in, label=label)
                        r_st_in.raise_for_status()
                        st_list_in = r_st_in.json().get("startups", [])
                        if not st_list_in or st_list_in[0].get("startup_slug") != "hyperbase" or not st_list_in[0].get("interest_match"):
                            raise AssertionError(f"Expected hyperbase boosted to rank #1 for local-first-dev-infra, got {st_list_in[:2]}")

                        r_sess_in = client.post("/sessions", json={"startup_slug": "hyperbase"})
                        _print_step("POST", "/sessions (hyperbase in-domain preferred)", r_sess_in, label=label)
                        r_sess_in.raise_for_status()
                        qs_in = r_sess_in.json().get("questions", [])
                        if not qs_in or qs_in[0].get("project_name") != "EdgeSync":
                            raise AssertionError(f"Expected in-domain EdgeSync question first, got {qs_in}")

                        # (b) Selected domain with no verified projects (embedded-firmware)
                        r_int_empty = client.put(
                            f"/candidates/{dom_cand_id}/interests",
                            json={"interest_domains": ["embedded-firmware"]},
                        )
                        empty_sum = r_int_empty.json().get("in_domain_summary", {})
                        _print_step(
                            "PUT",
                            f"/candidates/{dom_cand_id}/interests (embedded-firmware empty)",
                            r_int_empty,
                            f"in_domain_verified={empty_sum.get('in_domain_verified_projects')}, closest={len(empty_sum.get('closest_verified_work', []))}",
                            label=label,
                        )
                        r_int_empty.raise_for_status()
                        if (
                            empty_sum.get("in_domain_verified_projects") != 0
                            or not empty_sum.get("closest_verified_work")
                            or "not treated as evidence" not in empty_sum.get("message", "").lower()
                        ):
                            raise AssertionError(f"Expected empty-domain summary with 0 & closest_verified_work, got {empty_sum}")

                        r_sess_empty = client.post("/sessions", json={"startup_slug": "voltcore"})
                        _print_step(
                            "POST",
                            "/sessions (voltcore empty selected domain)",
                            r_sess_empty,
                            f"weak_match={r_sess_empty.json().get('weak_match')}, in_domain={r_sess_empty.json().get('in_domain_verified_projects')}",
                            label=label,
                        )
                        r_sess_empty.raise_for_status()
                        sess_empty_json = r_sess_empty.json()
                        if (
                            not sess_empty_json.get("weak_match")
                            or sess_empty_json.get("in_domain_verified_projects") != 0
                            or not sess_empty_json.get("closest_verified_work")
                        ):
                            raise AssertionError(f"Expected weak_match + in_domain_verified_projects=0 for empty domain session, got {sess_empty_json}")

                        # (c) Corrected tag changing project weight without changing verdicts
                        r_int_ml = client.put(
                            f"/candidates/{dom_cand_id}/interests",
                            json={"interest_domains": ["applied-ml-vision"]},
                        )
                        _print_step("PUT", f"/candidates/{dom_cand_id}/interests (applied-ml-vision)", r_int_ml, label=label)
                        r_int_ml.raise_for_status()

                        st_before = client.get(f"/candidates/{dom_cand_id}/startups").json()["startups"]
                        vf_before = next(s for s in st_before if s["startup_slug"] == "verifield")
                        ed_w_before = vf_before.get("project_domain_weights", {}).get("EdgeSync", {}).get("weight")
                        if ed_w_before != 0.3:
                            raise AssertionError(f"Expected EdgeSync weight 0.3 ('other' vs applied-ml-vision) before correction, got {vf_before}")

                        # (c1) Refuse tag correction with no evidence or fabricated evidence
                        r_no_ev = client.patch(
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                            json={"tags": [{"domain": "applied-ml-vision", "evidence": []}]},
                        )
                        _print_step("PATCH", f"/candidates/{dom_cand_id}/projects/EdgeSync/domains (empty evidence)", r_no_ev, label=label)
                        if r_no_ev.status_code != 400 or not isinstance(r_no_ev.json().get("detail"), str):
                            raise AssertionError(f"Expected 400 plain rejection on empty evidence, got {r_no_ev.status_code}: {r_no_ev.text}")

                        r_fake_ev = client.patch(
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                            json={
                                "tags": [
                                    {
                                        "domain": "applied-ml-vision",
                                        "evidence": [{"kind": "dependency", "detail": "nonexistent-cuda-lib"}],
                                    }
                                ]
                            },
                        )
                        _print_step("PATCH", f"/candidates/{dom_cand_id}/projects/EdgeSync/domains (fabricated evidence)", r_fake_ev, label=label)
                        if r_fake_ev.status_code != 400 or not isinstance(r_fake_ev.json().get("detail"), str):
                            raise AssertionError(f"Expected 400 plain rejection on fake evidence, got {r_fake_ev.status_code}: {r_fake_ev.text}")

                        r_too_many_dom = client.patch(
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                            json={
                                "tags": [
                                    {"domain": "applied-ml-vision", "evidence": [{"kind": "dependency", "detail": "sqlalchemy"}]},
                                    {"domain": "ml-infrastructure", "evidence": [{"kind": "language", "detail": "Python"}]},
                                    {"domain": "distributed-backend", "evidence": [{"kind": "dependency", "detail": "fastapi"}]},
                                ]
                            },
                        )
                        _print_step("PATCH", f"/candidates/{dom_cand_id}/projects/EdgeSync/domains (>2 domains)", r_too_many_dom, label=label)
                        if r_too_many_dom.status_code != 400:
                            raise AssertionError(f"Expected 400 for >2 domains, got {r_too_many_dom.status_code}")

                        # (c2) Non-indicator valid dependency ('sqlalchemy') for applied-ml-vision -> candidate-corrected, unverified & stays 0.3
                        r_patch_tag = client.patch(
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                            json={
                                "tags": [
                                    {
                                        "domain": "applied-ml-vision",
                                        "evidence": [{"kind": "dependency", "detail": "sqlalchemy"}],
                                    }
                                ]
                            },
                        )
                        _print_step(
                            "PATCH",
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains (sqlalchemy -> unverified)",
                            r_patch_tag,
                            f"source={r_patch_tag.json().get('source')}, verified={r_patch_tag.json().get('verified')}, used={r_patch_tag.json().get('tag_corrections_used')}",
                            label=label,
                        )
                        r_patch_tag.raise_for_status()
                        patch_json = r_patch_tag.json()
                        if patch_json.get("source") != "candidate-corrected, unverified" or patch_json.get("label") != "candidate-corrected, unverified":
                            raise AssertionError(f"Expected source/label='candidate-corrected, unverified', got {patch_json}")
                        if patch_json.get("verified") is not False or not patch_json.get("message"):
                            raise AssertionError(f"Expected verified=False with explanation message, got {patch_json}")
                        if patch_json.get("tag_corrections_used") != 1:
                            raise AssertionError(f"Expected tag_corrections_used=1, got {patch_json}")

                        st_after = client.get(f"/candidates/{dom_cand_id}/startups").json()["startups"]
                        vf_after = next(s for s in st_after if s["startup_slug"] == "verifield")
                        ed_w_after = vf_after.get("project_domain_weights", {}).get("EdgeSync", {}).get("weight")
                        if ed_w_after != 0.3 or vf_after["overall"] != vf_before["overall"]:
                            raise AssertionError(
                                f"Expected unverified sqlalchemy correction to keep EdgeSync at 0.3 and fit unchanged: "
                                f"weight={ed_w_after}, before={vf_before['overall']}, after={vf_after['overall']}"
                            )

                        dm_an_after = client.get(f"/candidates/{dom_cand_id}/analysis").json()
                        after_verdicts = [
                            (r.get("project_name"), r.get("claim_text"), r.get("verdict"))
                            for r in dm_an_after.get("evidence_report", {}).get("results", [])
                        ]
                        if after_verdicts != base_verdicts or dm_an_after.get("evidence_gate_passed") != dm_an_base.get("evidence_gate_passed"):
                            raise AssertionError("Correcting project domain tag must NOT alter claim verdicts or evidence_gate_passed")

                        # (c3) Unlock disclosure labels: EdgeSync candidate-corrected, unverified; QueueCraft llm-tagged
                        r_dm_sess = client.post("/sessions", json={"startup_slug": "verifield"})
                        _print_step("POST", "/sessions (verifield for unlock labels)", r_dm_sess, label=label)
                        r_dm_sess.raise_for_status()
                        dm_sid = r_dm_sess.json()["session_id"]
                        for q in r_dm_sess.json()["questions"]:
                            ans_txt = "Implemented idempotent outbox replay using sequence numbers, bounded backoff, and durable checkpoints."
                            client.post(f"/sessions/{dm_sid}/answer", json={"question_id": q["id"], "answer": ans_txt}).raise_for_status()
                            client.post(f"/sessions/{dm_sid}/followup", json={"question_id": q["id"], "answer": ans_txt}).raise_for_status()
                        r_dm_unl = client.post(f"/sessions/{dm_sid}/unlock")
                        _print_step(
                            "POST",
                            f"/sessions/{dm_sid}/unlock (tag labels)",
                            r_dm_unl,
                            f"tags={[(t['project_name'], t['label']) for t in r_dm_unl.json().get('project_domain_tags', [])]}",
                            label=label,
                        )
                        r_dm_unl.raise_for_status()
                        unl_json = r_dm_unl.json()
                        tag_labels = {t["project_name"]: t["label"] for t in unl_json.get("project_domain_tags", [])}
                        w_labels = {k: v["label"] for k, v in unl_json.get("domain_weights", {}).items()}
                        if tag_labels.get("EdgeSync") != "candidate-corrected, unverified" or tag_labels.get("QueueCraft") != "llm-tagged":
                            raise AssertionError(f"Expected EdgeSync='candidate-corrected, unverified' and QueueCraft='llm-tagged' in unlock tags, got {tag_labels}")
                        if w_labels.get("EdgeSync") != "candidate-corrected, unverified" or w_labels.get("QueueCraft") != "llm-tagged":
                            raise AssertionError(f"Expected EdgeSync='candidate-corrected, unverified' and QueueCraft='llm-tagged' in domain_weights, got {w_labels}")
                        if unl_json.get("domain_weights", {}).get("EdgeSync", {}).get("weight") != 0.3:
                            raise AssertionError(f"Expected unverified EdgeSync weight 0.3 in unlock domain_weights, got {unl_json.get('domain_weights')}")

                        # (c4) Indicator-matched citation ('torch') for applied-ml-vision reaches 1.0, then cap at 5
                        r_patch_torch = client.patch(
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                            json={
                                "tags": [
                                    {
                                        "domain": "applied-ml-vision",
                                        "evidence": [{"kind": "dependency", "detail": "torch"}],
                                    }
                                ]
                            },
                        )
                        _print_step(
                            "PATCH",
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains (torch -> verified)",
                            r_patch_torch,
                            f"source={r_patch_torch.json().get('source')}, verified={r_patch_torch.json().get('verified')}, used={r_patch_torch.json().get('tag_corrections_used')}",
                            label=label,
                        )
                        r_patch_torch.raise_for_status()
                        torch_json = r_patch_torch.json()
                        if torch_json.get("source") != "candidate-corrected" or torch_json.get("label") != "candidate-corrected" or torch_json.get("verified") is not True:
                            raise AssertionError(f"Expected verified candidate-corrected for torch, got {torch_json}")
                        if torch_json.get("tag_corrections_used") != 2:
                            raise AssertionError(f"Expected tag_corrections_used=2, got {torch_json}")

                        st_torch = client.get(f"/candidates/{dom_cand_id}/startups").json()["startups"]
                        vf_torch = next(s for s in st_torch if s["startup_slug"] == "verifield")
                        ed_w_torch = vf_torch.get("project_domain_weights", {}).get("EdgeSync", {}).get("weight")
                        if ed_w_torch != 1.0 or vf_torch["overall"] <= vf_before["overall"]:
                            raise AssertionError(
                                f"Expected torch citation to lift EdgeSync weight to 1.0 and fit overall: "
                                f"weight={ed_w_torch}, before={vf_before['overall']}, after={vf_torch['overall']}"
                            )

                        # Remaining 3 corrections reach cap=5
                        for corr_idx in range(3):
                            r_more = client.patch(
                                f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                                json={
                                    "tags": [
                                        {
                                            "domain": "applied-ml-vision",
                                            "evidence": [{"kind": "dependency", "detail": "torch" if corr_idx % 2 == 0 else "sqlalchemy"}],
                                        }
                                    ]
                                },
                            )
                            r_more.raise_for_status()
                        r_over_cap = client.patch(
                            f"/candidates/{dom_cand_id}/projects/EdgeSync/domains",
                            json={
                                "tags": [
                                    {
                                        "domain": "applied-ml-vision",
                                        "evidence": [{"kind": "dependency", "detail": "sqlalchemy"}],
                                    }
                                ]
                            },
                        )
                        _print_step("PATCH", f"/candidates/{dom_cand_id}/projects/EdgeSync/domains (6th over cap)", r_over_cap, label=label)
                        if r_over_cap.status_code != 429:
                            raise AssertionError(f"Expected 429 when exceeding max_tag_corrections=5, got {r_over_cap.status_code}")
                    finally:
                        if dom_cand_id is not None:
                            r_del_dm = client.delete(f"/candidates/{dom_cand_id}")
                            _print_step("DELETE", f"/candidates/{dom_cand_id}", r_del_dm, label=label)

                    print("\n--- OFFLINE OUTREACH DRAFT & PROOF CARD FLOW ---")
                    for bad_user, bad_label in (
                        ("dev-draft-long", ">100 words rejected from LLM"),
                        ("dev-draft-unverified", "unverified claim rejected from LLM"),
                    ):
                        bad_cid = None
                        try:
                            r_bl = client.get(f"/auth/dev-login?user={bad_user}")
                            r_bl.raise_for_status()
                            bad_cid = r_bl.json()["candidate"]["id"]
                            client.post(
                                "/candidates",
                                json={"processing_notice_accepted": True, "data_consent": False},
                            ).raise_for_status()
                            client.post(
                                f"/candidates/{bad_cid}/analyze",
                                files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                            ).raise_for_status()
                            for _ in range(120):
                                st_b = client.get(f"/candidates/{bad_cid}/analysis").json().get("status")
                                if st_b in ("done", "failed"):
                                    break
                                time.sleep(0.25)
                            r_bs = client.post("/sessions", json={"startup_slug": args.startup})
                            r_bs.raise_for_status()
                            bsid = r_bs.json()["session_id"]
                            for q in r_bs.json()["questions"]:
                                ans = "Implemented durable SQLite outbox queue with sequence numbers and idempotent replay across reconnects."
                                client.post(f"/sessions/{bsid}/answer", json={"question_id": q["id"], "answer": ans}).raise_for_status()
                                client.post(f"/sessions/{bsid}/followup", json={"question_id": q["id"], "answer": ans}).raise_for_status()
                            client.post(f"/sessions/{bsid}/unlock").raise_for_status()
                            r_bad_draft = client.post(f"/sessions/{bsid}/outreach-draft", json={})
                            _print_step("POST", f"/sessions/{bsid}/outreach-draft ({bad_label})", r_bad_draft, label=label)
                            if r_bad_draft.status_code != 400:
                                raise AssertionError(f"Expected 400 rejecting {bad_label}, got {r_bad_draft.status_code}: {r_bad_draft.text}")
                        finally:
                            if bad_cid is not None:
                                client.delete(f"/candidates/{bad_cid}")

                    proof_cand_id = None
                    try:
                        r_pl = client.get("/auth/dev-login?user=dev-proof-tester")
                        _print_step("GET", "/auth/dev-login?user=dev-proof-tester", r_pl, label=label)
                        r_pl.raise_for_status()
                        proof_cand_id = r_pl.json()["candidate"]["id"]

                        client.post(
                            "/candidates",
                            json={"processing_notice_accepted": True, "data_consent": False},
                        ).raise_for_status()
                        client.post(
                            f"/candidates/{proof_cand_id}/analyze",
                            files={"file": (pdf_name, pdf_bytes, "application/pdf")},
                        ).raise_for_status()
                        for _ in range(120):
                            an_p = client.get(f"/candidates/{proof_cand_id}/analysis").json()
                            if an_p.get("status") in ("done", "failed"):
                                break
                            time.sleep(0.25)

                        r_ps = client.post("/sessions", json={"startup_slug": args.startup})
                        r_ps.raise_for_status()
                        psid = r_ps.json()["session_id"]
                        for idx, q in enumerate(r_ps.json()["questions"]):
                            ans = (
                                "Implemented idempotent SQLite outbox replay with sequence checkpoints and <script>alert('xss')</script> guard."
                                if idx == 0
                                else "Bounded jittered exponential backoff retries avoid synchronous thundering-herd spikes."
                            )
                            client.post(f"/sessions/{psid}/answer", json={"question_id": q["id"], "answer": ans}).raise_for_status()
                            client.post(f"/sessions/{psid}/followup", json={"question_id": q["id"], "answer": ans}).raise_for_status()

                        # Outreach draft blocked before unlock
                        r_pre_unl = client.post(f"/sessions/{psid}/outreach-draft", json={})
                        _print_step("POST", f"/sessions/{psid}/outreach-draft (before unlock -> 403)", r_pre_unl, label=label)
                        if r_pre_unl.status_code != 403:
                            raise AssertionError(f"Expected 403 before unlock, got {r_pre_unl.status_code}")

                        r_punl = client.post(f"/sessions/{psid}/unlock")
                        r_punl.raise_for_status()
                        founder_email = r_punl.json()["founder"]["email"]

                        # Valid outreach draft after unlock (no founder email in response)
                        r_draft = client.post(f"/sessions/{psid}/outreach-draft", json={})
                        _print_step(
                            "POST",
                            f"/sessions/{psid}/outreach-draft",
                            r_draft,
                            f"words={r_draft.json().get('word_count') if r_draft.status_code == 200 else r_draft.text}",
                            label=label,
                        )
                        r_draft.raise_for_status()
                        dj = r_draft.json()
                        if dj.get("word_count", 999) >= 100 or "[Proof Card link]" not in dj.get("draft_text", ""):
                            raise AssertionError(f"Unexpected outreach draft payload: {dj}")
                        if founder_email.lower() in r_draft.text.lower() or not dj.get("mailto_link", "").startswith("mailto:?"):
                            raise AssertionError(f"Founder email must NOT appear in outreach draft response or mailto link: {dj}")
                        if not dj.get("copy_ready_text"):
                            raise AssertionError(f"Expected copy_ready_text in draft response: {dj}")

                        # Rejected edits: >100 words and unverified claim
                        over_100 = "In EdgeSync (edgesync/outbox.py:42), " + " ".join(["word"] * 105) + " [Proof Card link]"
                        r_edit_long = client.patch(
                            f"/sessions/{psid}/outreach-draft",
                            json={"subject": dj["subject"], "draft_text": over_100},
                        )
                        _print_step("PATCH", f"/sessions/{psid}/outreach-draft (>100 words rejected)", r_edit_long, label=label)
                        if r_edit_long.status_code != 400:
                            raise AssertionError(f"Expected 400 for >100 words edit, got {r_edit_long.status_code}")

                        unverified_edit = (
                            "In EdgeSync (edgesync/outbox.py:42), I also reduced tail p99 sync latency by 40% in LegacyTool. "
                            "Full context: [Proof Card link]"
                        )
                        r_edit_unv = client.patch(
                            f"/sessions/{psid}/outreach-draft",
                            json={"subject": dj["subject"], "draft_text": unverified_edit},
                        )
                        _print_step("PATCH", f"/sessions/{psid}/outreach-draft (unverified claim rejected)", r_edit_unv, label=label)
                        if r_edit_unv.status_code != 400:
                            raise AssertionError(f"Expected 400 for unverified claim edit, got {r_edit_unv.status_code}")

                        # Proof Card approve-before-create check
                        r_no_prev = client.post(
                            f"/candidates/{proof_cand_id}/proof-cards",
                            json={"session_id": psid, "approve": True},
                        )
                        _print_step("POST", f"/candidates/{proof_cand_id}/proof-cards (approve without preview -> 400)", r_no_prev, label=label)
                        if r_no_prev.status_code != 400:
                            raise AssertionError(f"Expected 400 requiring preview before approve, got {r_no_prev.status_code}")

                        # Preview step creates 0 cards
                        r_prev = client.post(
                            f"/candidates/{proof_cand_id}/proof-cards",
                            json={"session_id": psid},
                        )
                        _print_step("POST", f"/candidates/{proof_cand_id}/proof-cards (preview)", r_prev, label=label)
                        r_prev.raise_for_status()
                        pj = r_prev.json()
                        if not pj.get("preview") or pj.get("created") is not False:
                            raise AssertionError(f"Expected preview=True created=False, got {pj}")
                        prev_card = pj["card"]
                        if "claims checked" not in prev_card["counts"]["summary_text"] or "supported at the shown strength" not in prev_card["counts"]["summary_text"]:
                            raise AssertionError(f"Expected summary count text, got {prev_card['counts']}")
                        if founder_email.lower() in r_prev.text.lower() or "reduced tail p99 sync latency" in str(prev_card.get("verified_projects")).lower():
                            raise AssertionError("Preview leaked founder email or presented unverified claim as verified")
                        cards_before = client.get(f"/candidates/{proof_cand_id}/proof-cards").json()["cards"]
                        if cards_before:
                            raise AssertionError(f"Preview step must not persist a Proof Card: {cards_before}")

                        # Approve creates card #1
                        r_create1 = client.post(
                            f"/candidates/{proof_cand_id}/proof-cards",
                            json={"session_id": psid, "approve": True, "preview_digest": pj["preview_digest"]},
                        )
                        _print_step("POST", f"/candidates/{proof_cand_id}/proof-cards (approve create #1)", r_create1, label=label)
                        if r_create1.status_code != 201:
                            raise AssertionError(f"Expected 201 creating proof card, got {r_create1.status_code}: {r_create1.text}")
                        c1 = r_create1.json()
                        tok1 = c1["token"]
                        if len(tok1) < 43:
                            raise AssertionError(f"Expected >=32 random bytes token, got len={len(tok1)}")

                        # Public fetch (no cookies!) verifies headers, noindex, escaping of <script>
                        with httpx.Client(base_url=base_url, timeout=30.0) as pub_client:
                            r_pub1 = pub_client.get(f"/proof/{tok1}")
                            _print_step("GET", f"/proof/{tok1[:10]}... (public view + escaped XSS)", r_pub1, label=label)
                            if r_pub1.status_code != 200:
                                raise AssertionError(f"Expected 200 viewing active proof card, got {r_pub1.status_code}")
                            if r_pub1.headers.get("X-Robots-Tag") != "noindex, nofollow":
                                raise AssertionError(f"Missing X-Robots-Tag header: {r_pub1.headers}")
                            if r_pub1.headers.get("Referrer-Policy") != "no-referrer":
                                raise AssertionError(f"Missing Referrer-Policy header: {r_pub1.headers}")
                            if "script-src 'none'" not in (r_pub1.headers.get("Content-Security-Policy") or ""):
                                raise AssertionError(f"Missing strict CSP without scripts: {r_pub1.headers}")
                            if '<meta name="robots" content="noindex, nofollow">' not in r_pub1.text:
                                raise AssertionError("Missing <meta name='robots' content='noindex, nofollow'>")
                            if "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;" not in r_pub1.text or "<script" in r_pub1.text.lower():
                                raise AssertionError("Script tag inside answer was NOT properly escaped!")
                            if founder_email.lower() in r_pub1.text.lower():
                                raise AssertionError("Founder email leaked on public Proof Card")

                            # Revoke card #1
                            r_rev_api = client.post(f"/candidates/{proof_cand_id}/proof-cards/{c1['id']}/revoke")
                            _print_step("POST", f"/candidates/{proof_cand_id}/proof-cards/{c1['id']}/revoke", r_rev_api, label=label)
                            r_rev_api.raise_for_status()

                            # Create card #2 and force expiry in DB; create card #3 for DELETE test
                            c2 = client.post(
                                f"/candidates/{proof_cand_id}/proof-cards",
                                json={"session_id": psid, "approve": True, "preview_digest": pj["preview_digest"]},
                            ).json()
                            c3 = client.post(
                                f"/candidates/{proof_cand_id}/proof-cards",
                                json={"session_id": psid, "approve": True, "preview_digest": pj["preview_digest"]},
                            ).json()
                            from datetime import timedelta
                            from backend.app.database import SessionLocal
                            from backend.app.models import ProofCardRecord, utcnow

                            db_exp = SessionLocal()
                            try:
                                c2_row = db_exp.query(ProofCardRecord).filter(ProofCardRecord.id == c2["id"]).first()
                                c2_row.expires_at = utcnow() - timedelta(minutes=5)
                                db_exp.commit()
                            finally:
                                db_exp.close()

                            r_unk = pub_client.get(f"/proof/{'Z' * 43}")
                            r_rev_pub = pub_client.get(f"/proof/{tok1}")
                            r_exp_pub = pub_client.get(f"/proof/{c2['token']}")
                            _print_step("GET", "/proof/<unknown|revoked|expired> (identical 404 check)", r_unk, label=label)
                            if not (r_unk.status_code == r_rev_pub.status_code == r_exp_pub.status_code == 404):
                                raise AssertionError(
                                    f"Expected 404 across unknown/revoked/expired, got {r_unk.status_code}/{r_rev_pub.status_code}/{r_exp_pub.status_code}"
                                )
                            if not (r_unk.text == r_rev_pub.text == r_exp_pub.text):
                                raise AssertionError("Expected identical HTML body across unknown, revoked, and expired tokens")
                            if "no longer available" not in r_unk.text.lower():
                                raise AssertionError("Unavailable page missing 'no longer available' wording")

                            # Active card #3 must become unavailable after DELETE /candidates/{id}
                            if pub_client.get(f"/proof/{c3['token']}").status_code != 200:
                                raise AssertionError("Expected active card #3 to return 200 before candidate deletion")
                            r_del_pr = client.delete(f"/candidates/{proof_cand_id}")
                            _print_step("DELETE", f"/candidates/{proof_cand_id} (deletes proof cards)", r_del_pr, label=label)
                            r_del_pr.raise_for_status()
                            proof_cand_id = None
                            r_after_del = pub_client.get(f"/proof/{c3['token']}")
                            if r_after_del.status_code != 404 or r_after_del.text != r_unk.text:
                                raise AssertionError("Proof Card remained accessible after DELETE /candidates/{id}")
                            db_chk = SessionLocal()
                            try:
                                rem_cards = db_chk.query(ProofCardRecord).filter(ProofCardRecord.id == c3["id"]).count()
                                if rem_cards != 0:
                                    raise AssertionError(f"Expected ProofCardRecord deleted from DB, found {rem_cards}")
                            finally:
                                db_chk.close()
                    finally:
                        if proof_cand_id is not None:
                            client.delete(f"/candidates/{proof_cand_id}")
            finally:
                if candidate_id is not None:
                    try:
                        client.delete(f"/candidates/{candidate_id}", timeout=5.0)
                    except Exception:
                        pass
    finally:
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server_proc.kill()

    summary = format_cache_summary(CACHE_ROOT_DIR)
    if args.offline:
        print(f"OFFLINE smoke run complete | {summary}")
    else:
        print(summary)


if __name__ == "__main__":
    main()
