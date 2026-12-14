from datetime import timedelta
import hashlib
import html
import json
import re
import secrets
import threading
import time
from urllib.parse import urlparse

from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.models import (
    Candidate,
    DisputeRecord,
    ProjectDomainTagRecord,
    ProofCardRecord,
    TestSessionRecord,
    utcnow,
)
from backend.app.schemas import EvidenceReport, Question, StartupProfile, Verdict
from backend.app.services.domain_tagger import normalize_tag_source

PROOF_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_LINE_REF_PATTERN = re.compile(r"^(.+?):(\d+)$")

PROOF_SECURITY_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'none'; "
        "script-src 'none'; "
        "style-src 'unsafe-inline'; "
        "base-uri 'none'; "
        "form-action 'none'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}

_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_BUCKETS: dict[str, list[float]] = {}
_LAST_PRUNE_AT = 0.0


def generate_proof_token() -> str:
    # 32 random bytes (~43 URL-safe base64 characters)
    return secrets.token_urlsafe(32)


def is_valid_proof_token_format(token: str) -> bool:
    return bool(token and PROOF_TOKEN_PATTERN.match(token))


def check_proof_view_rate_limit(client_ip: str) -> tuple[bool, int]:
    """Enforce in-memory per-IP rate limit without persisting viewer identifiers."""
    global _LAST_PRUNE_AT
    now = time.monotonic()
    limit = max(1, int(settings.proof_card_view_rate_limit))
    window = max(1, int(settings.proof_card_view_window_seconds))
    cutoff = now - window
    key = (client_ip or "unknown").strip() or "unknown"

    with _RATE_LIMIT_LOCK:
        if now - _LAST_PRUNE_AT >= window:
            stale = [ip for ip, stamps in _RATE_LIMIT_BUCKETS.items() if not any(ts >= cutoff for ts in stamps)]
            for ip in stale:
                _RATE_LIMIT_BUCKETS.pop(ip, None)
            _LAST_PRUNE_AT = now

        recent = [ts for ts in _RATE_LIMIT_BUCKETS.get(key, []) if ts >= cutoff]
        if len(recent) >= limit:
            retry_after = max(1, int(window - (now - recent[0])) + 1)
            _RATE_LIMIT_BUCKETS[key] = recent
            return False, retry_after

        recent.append(now)
        _RATE_LIMIT_BUCKETS[key] = recent
        return True, 0


def reset_proof_view_rate_limits() -> None:
    with _RATE_LIMIT_LOCK:
        _RATE_LIMIT_BUCKETS.clear()


def _parse_evidence_ref(kind: str, detail: str) -> dict:
    clean_detail = (detail or "").strip()
    file_path = None
    line_num = None
    if kind in ("file", "fetched_file"):
        match = _LINE_REF_PATTERN.match(clean_detail)
        if match:
            file_path = match.group(1).strip()
            line_num = int(match.group(2))
        else:
            file_path = clean_detail
    return {
        "kind": kind,
        "detail": clean_detail,
        "file_path": file_path,
        "line_number": line_num,
    }


def _safe_github_repo_url(repo_full_name: str | None) -> str | None:
    if not repo_full_name or "/" not in repo_full_name:
        return None
    clean = repo_full_name.strip()
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", clean):
        return None
    url = f"https://github.com/{clean}"
    parsed = urlparse(url)
    if parsed.scheme == "https" and parsed.netloc == "github.com":
        return url
    return None


def compute_preview_digest(snapshot: dict) -> str:
    canonical = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_proof_card_snapshot(
    db: Session,
    candidate: Candidate,
    session_rec: TestSessionRecord,
    report: EvidenceReport,
    startup: StartupProfile,
) -> dict:
    """Build deterministic Proof Card content excluding PII, resume text, founder email, and INSUFFICIENT claims."""
    results = list(report.results or [])
    claims_checked = len(results)
    verified_results = [r for r in results if r.verdict in (Verdict.STRONG, Verdict.MODERATE)]
    strong_count = sum(1 for r in verified_results if r.verdict == Verdict.STRONG)
    moderate_count = sum(1 for r in verified_results if r.verdict == Verdict.MODERATE)
    claims_supported = len(verified_results)

    verified_by_project: dict[str, list] = {}
    for res in verified_results:
        verified_by_project.setdefault(res.project_name.strip().lower(), []).append(res)

    verified_projects: list[dict] = []
    for proj in report.projects or []:
        if not proj.evidenced:
            continue
        proj_claims_raw = verified_by_project.get(proj.project_name.strip().lower(), [])
        if not proj_claims_raw:
            continue
        claims_out = []
        for res in proj_claims_raw:
            claims_out.append(
                {
                    "claim_text": res.claim_text,
                    "claim_type": res.claim_type,
                    "strength": res.verdict.value,
                    "contribution_label": res.contribution_label,
                    "verdict_cap": res.verdict_cap,
                    "evidence_refs": [
                        _parse_evidence_ref(ev.kind, ev.detail)
                        for ev in (res.evidence or [])
                    ],
                }
            )
        verified_projects.append(
            {
                "project_name": proj.project_name,
                "repo": proj.repo,
                "repo_url": _safe_github_repo_url(proj.repo),
                "not_owned": bool(proj.not_owned),
                "contribution_label": proj.contribution_label,
                "commit_share": proj.commit_share,
                "verdict_cap": proj.verdict_cap,
                "evidenced_reason": proj.evidenced_reason,
                "claims": claims_out,
            }
        )

    disputes = (
        db.query(DisputeRecord)
        .filter(DisputeRecord.candidate_id == candidate.id)
        .order_by(DisputeRecord.created_at.asc())
        .all()
    )
    disputed_projects = [
        {
            "project_name": d.project_name,
            "category": d.category,
            "status": d.status,
            "label": "self-reported, not verified by public code",
            "verified": False,
            "explanation": d.explanation,
        }
        for d in disputes
    ]

    tag_rows = (
        db.query(ProjectDomainTagRecord)
        .filter(ProjectDomainTagRecord.candidate_id == candidate.id)
        .order_by(ProjectDomainTagRecord.id.asc())
        .all()
    )
    domain_tags = []
    for row in tag_rows:
        src = normalize_tag_source(row.source)
        domain_tags.append(
            {
                "project_name": row.project_name,
                "domains": list(row.domains or []),
                "label": src,
                "verified": src != "candidate-corrected, unverified",
            }
        )

    questions = [Question.model_validate(q) for q in (session_rec.questions or [])]
    answers = dict(session_rec.answers or {})
    followups = dict(session_rec.followups or {})
    followup_answers = dict(session_rec.followup_answers or {})
    scores_by_q = {
        str(entry.get("question_id")): entry
        for entry in (session_rec.scores or [])
        if isinstance(entry, dict) and entry.get("question_id")
    }

    qa_entries: list[dict] = []
    for q in questions:
        sc = scores_by_q.get(q.id, {})
        qa_entries.append(
            {
                "question_id": q.id,
                "project_name": q.project_name,
                "startup_problem_id": q.startup_problem_id,
                "question_text": q.text,
                "grounded_in": [
                    _parse_evidence_ref(ref.kind, ref.detail)
                    for ref in (q.grounded_in or [])
                ],
                "answer": answers.get(q.id, ""),
                "followup_question": followups.get(q.id),
                "followup_answer": followup_answers.get(q.id),
                "combined_score": sc.get("combined_score", sc.get("score")),
            }
        )

    required_score = (
        settings.min_test_score_with_dispute
        if session_rec.used_dispute
        else settings.min_test_score
    )

    return {
        "schema_version": "proof_card_v1",
        "candidate_handle": candidate.github_username,
        "startup_slug": startup.slug,
        "startup_name": startup.name,
        "startup_domain": startup.domain,
        "gate_path": "dispute" if session_rec.used_dispute else "evidence",
        "used_dispute": bool(session_rec.used_dispute),
        "session_passed": bool(session_rec.passed),
        "session_total": session_rec.total,
        "required_score": required_score,
        "counts": {
            "claims_checked": claims_checked,
            "claims_supported": claims_supported,
            "strong_count": strong_count,
            "moderate_count": moderate_count,
            "summary_text": f"{claims_checked} claims checked, {claims_supported} supported at the shown strength",
        },
        "verified_projects": verified_projects,
        "disputed_projects": disputed_projects,
        "domain_tags": domain_tags,
        "answers": qa_entries,
    }


def serialize_proof_card_meta(rec: ProofCardRecord) -> dict:
    now = utcnow()
    is_revoked = rec.revoked_at is not None
    is_expired = now >= rec.expires_at
    if is_revoked:
        status = "revoked"
    elif is_expired:
        status = "expired"
    else:
        status = "active"
    counts = (rec.snapshot_data or {}).get("counts") or {}
    return {
        "id": rec.id,
        "candidate_id": rec.candidate_id,
        "session_id": rec.session_id,
        "startup_slug": rec.startup_slug,
        "token": rec.token,
        "public_url": f"/proof/{rec.token}",
        "status": status,
        "is_active": status == "active",
        "created_at": rec.created_at.isoformat(),
        "expires_at": rec.expires_at.isoformat(),
        "revoked_at": rec.revoked_at.isoformat() if rec.revoked_at else None,
        "view_count": rec.view_count or 0,
        "last_viewed_at": rec.last_viewed_at.isoformat() if rec.last_viewed_at else None,
        "summary_text": counts.get("summary_text", ""),
    }


def compute_expiry_time(created_at=None):
    base = created_at or utcnow()
    return base + timedelta(days=int(settings.proof_card_ttl_days))


def _esc(val: object) -> str:
    return html.escape("" if val is None else str(val), quote=True)


def render_unavailable_proof_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <meta name="referrer" content="no-referrer">
  <title>Proof Card Unavailable</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; padding: 24px 16px; background: #f6f7f9; color: #161b22; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.5; }
    .wrap { max-width: 680px; margin: 40px auto; background: #fff; border: 1px solid #d8dee6; border-radius: 8px; padding: 24px; }
    h1 { margin: 0 0 8px; font-size: 20px; }
    p { margin: 0; color: #57606a; font-size: 15px; }
  </style>
</head>
<body>
  <main class="wrap">
    <h1>Proof Card no longer available</h1>
    <p>This Proof Card is no longer available. It may have expired, been revoked by its author, or the link may be invalid.</p>
  </main>
</body>
</html>
"""


def render_rate_limited_html() -> str:
    return """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <meta name="referrer" content="no-referrer">
  <title>Rate Limit Exceeded</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; padding: 24px 16px; background: #f6f7f9; color: #161b22; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.5; }
    .wrap { max-width: 680px; margin: 40px auto; background: #fff; border: 1px solid #d8dee6; border-radius: 8px; padding: 24px; }
    h1 { margin: 0 0 8px; font-size: 20px; }
    p { margin: 0; color: #57606a; font-size: 15px; }
  </style>
</head>
<body>
  <main class="wrap">
    <h1>Too many requests</h1>
    <p>Rate limit exceeded while viewing Proof Cards. Please wait a moment and try again.</p>
  </main>
</body>
</html>
"""


def render_proof_card_html(rec: ProofCardRecord) -> str:
    snap = rec.snapshot_data or {}
    counts = snap.get("counts") or {}
    summary_text = counts.get("summary_text") or (
        f"{counts.get('claims_checked', 0)} claims checked, "
        f"{counts.get('claims_supported', 0)} supported at the shown strength"
    )
    strong_n = counts.get("strong_count", 0)
    mod_n = counts.get("moderate_count", 0)

    verified_html_parts: list[str] = []
    for proj in snap.get("verified_projects") or []:
        repo = proj.get("repo") or ""
        repo_url = _safe_github_repo_url(repo)
        repo_html = (
            f'<a href="{_esc(repo_url)}" rel="noopener noreferrer">{_esc(repo)}</a>'
            if repo_url
            else _esc(repo or "Linked repo")
        )
        contrib_badge = ""
        if proj.get("contribution_label"):
            share_pct = (
                f" ({proj['commit_share'] * 100:.1f}% commits)"
                if proj.get("commit_share") is not None
                else ""
            )
            cap_note = f", capped at {_esc(proj['verdict_cap'])}" if proj.get("verdict_cap") else ""
            contrib_badge = (
                f'<span class="badge warn">{_esc(proj["contribution_label"])}'
                f"{_esc(share_pct)}{cap_note}</span>"
            )

        claims_li: list[str] = []
        for cl in proj.get("claims") or []:
            refs_li: list[str] = []
            for ev in cl.get("evidence_refs") or []:
                ref_label = (
                    f"{ev.get('file_path')}:{ev['line_number']}"
                    if ev.get("file_path") and ev.get("line_number")
                    else ev.get("detail", "")
                )
                refs_li.append(f"<li><code>{_esc(ev.get('kind', ''))}</code>: <code>{_esc(ref_label)}</code></li>")
            refs_block = f"<ul>{''.join(refs_li)}</ul>" if refs_li else '<p class="muted">No file refs</p>'
            claims_li.append(
                f'<div class="claim">'
                f'<div class="claim-top"><span class="badge ok">{_esc(cl.get("strength", ""))}</span> '
                f'<span>{_esc(cl.get("claim_text", ""))}</span></div>'
                f"{refs_block}"
                f"</div>"
            )

        verified_html_parts.append(
            f'<article class="subcard">'
            f'<div class="row-between"><strong>{_esc(proj.get("project_name", ""))}</strong> '
            f'<span class="badge ok">verified by public code</span></div>'
            f'<div class="muted meta-line">Repo: {repo_html} {contrib_badge}</div>'
            f"{''.join(claims_li)}"
            f"</article>"
        )

    verified_section = (
        "".join(verified_html_parts)
        if verified_html_parts
        else '<p class="muted">No repositories independently met the public-code threshold.</p>'
    )

    disputed_parts: list[str] = []
    for d in snap.get("disputed_projects") or []:
        disputed_parts.append(
            f'<article class="subcard">'
            f'<div class="row-between"><strong>{_esc(d.get("project_name", ""))}</strong> '
            f'<span class="badge warn">{_esc(d.get("label", "self-reported, not verified by public code"))}</span></div>'
            f'<div class="muted meta-line">Category: {_esc(d.get("category", ""))} &middot; Status: {_esc(d.get("status", ""))}</div>'
            f'<p class="ans-text">{_esc(d.get("explanation", ""))}</p>'
            f"</article>"
        )
    disputed_section = (
        f'<section class="card"><h2>Self-Reported / Disputed Work</h2>{"".join(disputed_parts)}</section>'
        if disputed_parts
        else ""
    )

    tag_parts: list[str] = []
    for dt in snap.get("domain_tags") or []:
        doms = ", ".join(dt.get("domains") or []) or "untagged"
        lbl = dt.get("label", "llm-tagged")
        cls = "err" if lbl == "candidate-corrected, unverified" else ("warn" if lbl == "candidate-corrected" else "")
        tag_parts.append(
            f"<li><strong>{_esc(dt.get('project_name', ''))}</strong>: {_esc(doms)} "
            f'<span class="badge {cls}">{_esc(lbl)}</span></li>'
        )
    tags_section = (
        f'<section class="card"><h2>Project Domain Tags</h2><ul class="clean-list">{"".join(tag_parts)}</ul></section>'
        if tag_parts
        else ""
    )

    qa_parts: list[str] = []
    for idx, qa in enumerate(snap.get("answers") or [], start=1):
        refs = ", ".join(
            f"{g.get('file_path')}:{g['line_number']}" if g.get("file_path") and g.get("line_number") else g.get("detail", "")
            for g in (qa.get("grounded_in") or [])
        )
        fu_html = ""
        if qa.get("followup_question") or qa.get("followup_answer"):
            fu_html = (
                f'<div class="qa-sub">'
                f'<div><strong>Follow-up:</strong> {_esc(qa.get("followup_question", ""))}</div>'
                f'<p class="ans-text">{_esc(qa.get("followup_answer", ""))}</p>'
                f"</div>"
            )
        qa_parts.append(
            f'<article class="subcard">'
            f'<div class="row-between"><span class="badge">Q{idx} &middot; {_esc(qa.get("project_name", ""))}</span>'
            f'<span class="muted">Grounding: <code>{_esc(refs or "verified claim")}</code></span></div>'
            f'<p><strong>{_esc(qa.get("question_text", ""))}</strong></p>'
            f'<p class="ans-text">{_esc(qa.get("answer", ""))}</p>'
            f"{fu_html}"
            f"</article>"
        )
    answers_section = (
        f'<section class="card"><h2>Assessment Answers</h2>{"".join(qa_parts)}</section>'
        if qa_parts
        else ""
    )

    total_val = snap.get("session_total")
    req_val = snap.get("required_score")
    if total_val is not None:
        score_str = f"{float(total_val) * 100:.1f}%"
        req_str = f"{float(req_val) * 100:.0f}%" if req_val is not None else ""
        verification_line = (
            f'Assessment score: <strong>{_esc(score_str)}</strong> (required {_esc(req_str)}) &middot; '
            f'Verification path: <strong>{_esc(snap.get("gate_path", "evidence"))}</strong>'
        )
    else:
        verification_line = (
            f'Verification method: <strong>Public GitHub Evidence &amp; Fit Filters</strong> &middot; '
            f'Path: <strong>{_esc(snap.get("gate_path", "evidence"))}</strong>'
        )
    last_viewed = rec.last_viewed_at.strftime("%Y-%m-%d %H:%M UTC") if rec.last_viewed_at else "Just now"
    expires_str = rec.expires_at.strftime("%Y-%m-%d %H:%M UTC")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <meta name="referrer" content="no-referrer">
  <title>Knock Proof Card &mdash; @{_esc(snap.get("candidate_handle", ""))}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; padding: 16px 12px 40px; background: #f6f7f9; color: #161b22; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; line-height: 1.5; }}
    .wrap {{ max-width: 720px; margin: 0 auto; display: flex; flex-direction: column; gap: 14px; }}
    .card {{ background: #fff; border: 1px solid #d8dee6; border-radius: 8px; padding: 18px; overflow-wrap: anywhere; }}
    .subcard {{ border: 1px solid #d8dee6; border-radius: 6px; padding: 12px; margin-top: 10px; background: #fafbfc; overflow-wrap: anywhere; }}
    h1 {{ margin: 0 0 8px; font-size: 22px; }}
    h2 {{ margin: 0 0 8px; font-size: 17px; }}
    p {{ margin: 6px 0; }}
    .muted {{ color: #57606a; font-size: 13px; }}
    .meta-line {{ margin: 4px 0 8px; }}
    .row-between {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 12px; font-weight: 600; background: #eef2f6; color: #161b22; }}
    .badge.ok {{ background: #dafbe1; color: #116329; }}
    .badge.warn {{ background: #fff8c5; color: #6f4c00; }}
    .badge.err {{ background: #ffebe9; color: #cf222e; }}
    .summary-banner {{ background: #eef6ff; border: 1px solid #b6d4fe; border-radius: 6px; padding: 10px 12px; font-weight: 600; font-size: 14px; margin-top: 8px; }}
    .claim {{ border-top: 1px solid #e1e6ed; padding-top: 8px; margin-top: 8px; }}
    .claim-top {{ display: flex; flex-wrap: wrap; align-items: flex-start; gap: 8px; }}
    code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; background: #eef2f6; padding: 2px 5px; border-radius: 4px; word-break: break-word; }}
    ul {{ margin: 6px 0 0 18px; padding: 0; }}
    .clean-list {{ margin: 6px 0 0 18px; padding: 0; display: flex; flex-direction: column; gap: 6px; }}
    .ans-text {{ white-space: pre-wrap; overflow-wrap: anywhere; background: #ffffff; border: 1px solid #e1e6ed; border-radius: 4px; padding: 8px 10px; font-size: 14px; }}
    .qa-sub {{ margin-top: 8px; padding-left: 10px; border-left: 3px solid #0969da; }}
    @media (max-width: 600px) {{
      .card {{ padding: 14px; }}
      h1 {{ font-size: 19px; }}
    }}
  </style>
</head>
<body>
  <main class="wrap">
    <section class="card">
      <div class="row-between">
        <span class="badge">Knock Proof Card</span>
        <span class="badge ok">Target: {_esc(snap.get("startup_name", snap.get("startup_slug", "")))}</span>
      </div>
      <h1>@{_esc(snap.get("candidate_handle", ""))}</h1>
      <p class="muted">
        {verification_line}
      </p>
      <div class="summary-banner">
        {_esc(summary_text)} ({_esc(strong_n)} STRONG, {_esc(mod_n)} MODERATE)
      </div>
      <p class="muted" style="margin-top: 10px;">
        Expires: {_esc(expires_str)} &middot; Views: {_esc(rec.view_count)} &middot; Last viewed: {_esc(last_viewed)}
      </p>
    </section>

    <section class="card">
      <h2>Verified Projects &amp; Code References</h2>
      {verified_section}
    </section>

    {disputed_section}
    {tags_section}
    {answers_section}

    <footer class="muted" style="text-align: center;">
      Knock Evidence Proof Card &middot; Candidate-approved snapshot &middot; Unlisted (noindex)
    </footer>
  </main>
</body>
</html>
"""
