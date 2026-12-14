from datetime import timedelta
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
import time

from google.genai import errors as genai_errors
import httpx
from pydantic import ValidationError
from sqlalchemy.orm import Session

from backend.app.config import BASE_DIR, is_production_env, settings
from backend.app.database import SessionLocal
from backend.app.models import (
    Candidate,
    DisputeRecord,
    EvidenceReportRecord,
    FitResultRecord,
    GitHubProfileRecord,
    OnDemandFitRecord,
    ProjectDomainTagRecord,
    ResumeProfileRecord,
    TestSessionRecord,
    utcnow,
)
from backend.app.schemas import (
    ClaimResult,
    DomainTaggingResult,
    EvidenceReport,
    FitResult,
    GitHubProfile,
    ProjectDomainAssignment,
    ProjectSummary,
    RepoEvidence,
    ResumeProfile,
    StartupProfile,
    Verdict,
)
from backend.app.services.domain_tagger import (
    PROMPT_VERSION as DOMAIN_TAGGER_PROMPT_VERSION,
    normalize_tag_source,
    repo_evidence_options,
    tag_project_domains,
)
from backend.app.services.domain_taxonomy import compute_in_domain_summary
from backend.app.services.evidence_checker import (
    PROMPT_VERSION as EVIDENCE_PROMPT_VERSION,
    _match_linked_repo,
    _parse_github_repo_key,
    apply_repo_ownership_gate,
    check_resume,
)
from backend.app.services.fit_scorer import apply_startup_interest_ranking, score_fit
from backend.app.services.github_analyzer import (
    GITHUB_API_BASE,
    _request_with_rate_limit,
    analyze_github,
)
from backend.app.services.llm_client import (
    record_telemetry_event,
    scoped_llm_cache_dir,
    scoped_llm_call_counter,
    scoped_llm_stage,
)
from backend.app.services.pdf_extractor import extract_text, validate_is_resume_text
from backend.app.services.resume_parser import parse_resume
from backend.app.services.shortlist import shortlist_startups

logger = logging.getLogger(__name__)

STARTUPS_DIR = BASE_DIR / "data" / "startups"
CACHE_DIR = BASE_DIR / "samples" / ".cache"
CANDIDATES_CACHE_DIR = CACHE_DIR / "candidates"
RESUME_PROMPT_VERSION = "v1"
GITHUB_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
SAFE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_CLAIM_TYPE_LABELS = {
    "feature": "feature",
    "technology": "technology",
    "numeric_metric": "metric",
    "deployment": "deployment",
    "timeline": "timeline",
    "other": "project",
}
_CLAIM_PRIORITY = {
    "feature": 0,
    "numeric_metric": 1,
    "deployment": 2,
    "technology": 3,
    "timeline": 4,
    "other": 5,
}
_ACTION_PRIORITY = {
    "link_repo": 0,
    "confirm_email": 1,
    "dispute": 2,
    "add_output_files": 3,
}


class InvalidGitHubUsernameError(ValueError):
    pass


class GitHubUserNotFoundError(LookupError):
    pass


def verify_github_username(username: str) -> str:
    clean = username.strip().lstrip("@")
    if not clean or not GITHUB_USERNAME_PATTERN.match(clean):
        raise InvalidGitHubUsernameError(f"Invalid GitHub username: {username!r}")

    with httpx.Client(timeout=15.0, follow_redirects=True) as client:
        resp = _request_with_rate_limit(client, f"{GITHUB_API_BASE}/users/{clean}")
    if resp.status_code == 404:
        raise GitHubUserNotFoundError(f"GitHub user not found: {clean}")
    resp.raise_for_status()
    return clean


def candidate_cache_dir(candidate_id: str) -> Path:
    clean = str(candidate_id).strip()
    if not SAFE_ID_PATTERN.match(clean):
        raise ValueError("Invalid candidate_id for cache path")
    return CANDIDATES_CACHE_DIR / clean


def delete_candidate_cache(candidate_id: str) -> None:
    cdir = candidate_cache_dir(candidate_id)
    if cdir.exists():
        shutil.rmtree(cdir)


def load_startup_profile(slug: str) -> StartupProfile | None:
    path = STARTUPS_DIR / f"{slug}.json"
    if not path.exists():
        return None
    return StartupProfile.model_validate_json(path.read_text(encoding="utf-8"))


def load_all_startups() -> list[StartupProfile]:
    files = sorted(STARTUPS_DIR.glob("*.json"))
    return [StartupProfile.model_validate_json(p.read_text(encoding="utf-8")) for p in files]


def _collect_resume_links(profile: ResumeProfile) -> list[str]:
    links: list[str] = []
    for exp in profile.experience:
        links.extend(exp.links)
    for proj in profile.projects:
        links.extend(proj.links)
    return links


def _parsed_cache_path(raw_text: str) -> Path:
    text_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:16]
    return CACHE_DIR / f"parsed_{text_hash}_{settings.gemini_model}_{RESUME_PROMPT_VERSION}.json"


def _github_cache_path(
    username: str,
    links: list[str],
    confirmed_emails: list[str] | None = None,
    candidate_confirmed_emails: list[str] | None = None,
) -> Path:
    norm_emails = sorted({e.strip().lower() for e in (confirmed_emails or []) if e and e.strip()})
    norm_cand = sorted({e.strip().lower() for e in (candidate_confirmed_emails or []) if e and e.strip()})
    key_material = f"gh_v3|{username.lower()}|{'|'.join(sorted(links))}|{'|'.join(norm_emails)}|{'|'.join(norm_cand)}"
    key_hash = hashlib.sha256(key_material.encode("utf-8")).hexdigest()[:16]
    return CACHE_DIR / f"github_{username.lower()}_{key_hash}.json"


def _report_cache_path(resume: ResumeProfile, github: GitHubProfile) -> Path:
    content_hash = hashlib.sha256(
        f"{resume.model_dump_json()}|{github.model_dump_json()}".encode("utf-8")
    ).hexdigest()
    key = hashlib.sha256(
        f"gate_v3|{content_hash}|{settings.gemini_model}|{EVIDENCE_PROMPT_VERSION}".encode("utf-8")
    ).hexdigest()[:16]
    return CACHE_DIR / f"report_{key}.json"


def _domain_tags_cache_path(resume: ResumeProfile, github: GitHubProfile) -> Path:
    content_hash = hashlib.sha256(
        f"{[p.model_dump() for p in resume.projects]}|{github.model_dump_json()}".encode("utf-8")
    ).hexdigest()
    key = hashlib.sha256(
        f"domtags_v1|{content_hash}|{settings.gemini_model}|{DOMAIN_TAGGER_PROMPT_VERSION}".encode("utf-8")
    ).hexdigest()[:16]
    return CACHE_DIR / f"domtags_{key}.json"


def _clear_prior_analysis_rows(db: Session, candidate_id: str) -> None:
    db.query(FitResultRecord).filter(FitResultRecord.candidate_id == candidate_id).delete()
    db.query(ProjectDomainTagRecord).filter(ProjectDomainTagRecord.candidate_id == candidate_id).delete()
    db.query(EvidenceReportRecord).filter(EvidenceReportRecord.candidate_id == candidate_id).delete()
    db.query(GitHubProfileRecord).filter(GitHubProfileRecord.candidate_id == candidate_id).delete()
    db.query(ResumeProfileRecord).filter(ResumeProfileRecord.candidate_id == candidate_id).delete()
    db.commit()


def _extract_from_bytes(pdf_bytes: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(pdf_bytes)
        tmp_path = Path(tmp.name)
    try:
        return extract_text(tmp_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


_NOT_OWNED_FEEDBACK = (
    "This repo is not under your account. Link your own repo, or show your contribution."
)


def _format_not_owned_feedback(
    project_name: str,
    proj: "ProjectSummary | None",
    count_label: str | None = None,
) -> tuple[str, str]:
    min_commits = settings.min_linked_commits_foreign_repo
    min_share_pct = settings.min_foreign_commit_share * 100.0
    linked = proj.github_linked_commit_count if proj is not None else None
    total = proj.total_commit_count if proj is not None else None
    share = proj.commit_share if proj is not None else None

    if linked is not None and total is not None and total > 0:
        actual_share = share if share is not None else (linked / total)
        actual_str = f" (yours: {linked}/{total:,} = {actual_share * 100.0:.2f}%)"
    elif linked is not None:
        actual_str = f" (yours: {linked} GitHub-linked commit(s), {0.0 if share is None else share * 100.0:.2f}% share)"
    else:
        actual_str = ""

    prefix = f"{count_label} in '{project_name}'" if count_label else f"Project '{project_name}'"
    cap_note = "Even when qualified, claims on a non-owned repo are capped at MODERATE and labeled 'contribution to someone else's repo'."
    rule_detail = (
        f"A non-owned repo only counts toward the gate with >= {min_commits} GitHub-linked commits "
        f"and >= {min_share_pct:.0f}% of the repo's commits{actual_str}. {cap_note}"
    )
    summary = f"{prefix}: {_NOT_OWNED_FEEDBACK} {rule_detail}"
    how_to_fix = (
        f"{_NOT_OWNED_FEEDBACK} Non-owned repos require at least {min_commits} GitHub-linked commits "
        f"AND at least {min_share_pct:.0f}% commit share{actual_str}. {cap_note}"
    )
    return summary, how_to_fix


def _classify_group_action(
    project_name: str,
    claim_type: str,
    items: list[ClaimResult],
    proj: "ProjectSummary | None" = None,
) -> tuple[str, str, str, str]:
    count = len(items)
    label = _CLAIM_TYPE_LABELS.get(claim_type, claim_type)
    if any(c.not_owned or "not_owned" in c.signals for c in items):
        summary, how_to_fix = _format_not_owned_feedback(
            project_name,
            proj,
            count_label=f"{count} {label} claim(s)",
        )
        return (
            "link_repo",
            "DIFFERENT_ACCOUNT",
            summary,
            how_to_fix,
        )

    combined_notes = " ".join(
        f"{' '.join(c.signals)} {c.reason} {c.candidate_action or ''}" for c in items
    ).lower()
    is_experience = any(c.source_section == "experience" for c in items)

    if (
        "unlinked commits" in combined_notes
        or "confirm identity" in combined_notes
        or "confirm commit email" in combined_notes
    ):
        return (
            "dispute",
            "DIFFERENT_ACCOUNT",
            f"{count} {label} claim(s) in '{project_name}' match commits from an email not verified on your GitHub account.",
            f"Submit a dispute under DIFFERENT_ACCOUNT for '{project_name}' with claimed_emails (marked candidate-confirmed), or verify that commit email in GitHub Settings and log in again.",
        )

    if is_experience and (
        any(c.matched_repo is None for c in items)
        or "no linked public repo" in combined_notes
        or "404" in combined_notes
    ):
        return (
            "dispute",
            "CLIENT_WORK",
            f"{count} {label} claim(s) in '{project_name}' come from employer or client work without a public repo.",
            f"Submit a CLIENT_WORK dispute for '{project_name}' explaining your system design and trade-offs (no confidential client details required).",
        )

    if "private" in combined_notes or "404" in combined_notes:
        return (
            "dispute",
            "PRIVATE_REPO",
            f"{count} {label} claim(s) in '{project_name}' point to a private or inaccessible repository.",
            f"Submit a PRIVATE_REPO dispute for '{project_name}' explaining its design reasoning, or make the repository public and re-run analysis.",
        )

    suggested = sorted({c.suggested_repo for c in items if c.suggested_repo})
    if (
        suggested
        or any(c.matched_repo is None for c in items)
        or "no linked public repo" in combined_notes
        or "repo that is not linked" in combined_notes
        or "link a public repo" in combined_notes
    ):
        if suggested:
            return (
                "link_repo",
                "CHECKER_MISSED_CONTEXT",
                f"{count} {label} claim(s) in '{project_name}' reference another repository.",
                f"Link the repository on your resume ({', '.join(suggested[:2])}), or submit a CHECKER_MISSED_CONTEXT dispute if the code lives inside the already-linked repo.",
            )
        return (
            "dispute",
            "PRIVATE_REPO",
            f"{count} {label} claim(s) in '{project_name}' have no linked public repository.",
            f"Add a public GitHub URL on your resume for '{project_name}', or submit a PRIVATE_REPO dispute (personal private repo) or CLIENT_WORK dispute (company/client work).",
        )

    if (
        claim_type in ("numeric_metric", "deployment")
        or "numbers not found" in combined_notes
        or "deploy config" in combined_notes
        or "live homepage" in combined_notes
        or "benchmark" in combined_notes
        or "output" in combined_notes
    ):
        if claim_type == "numeric_metric":
            return (
                "add_output_files",
                "CHECKER_MISSED_CONTEXT",
                f"{count} metric claim(s) in '{project_name}' could not be verified from repository files or README.",
                f"Commit benchmark/output logs in '{project_name}', or submit a CHECKER_MISSED_CONTEXT dispute if the metrics come from another branch or external run.",
            )
        return (
            "add_output_files",
            "CHECKER_MISSED_CONTEXT",
            f"{count} {label} claim(s) in '{project_name}' lacked verifiable config or output artifacts in the checked files.",
            f"Add output files or deploy config in '{project_name}', or submit a CHECKER_MISSED_CONTEXT dispute pointing to where it is configured.",
        )

    return (
        "dispute",
        "CHECKER_MISSED_CONTEXT",
        f"{count} {label} claim(s) in '{project_name}' were not matched directly to checked code snippets.",
        f"Submit a CHECKER_MISSED_CONTEXT dispute explaining where this feature lives in '{project_name}' (or use PRIVATE_REPO / CLIENT_WORK if the main implementation is non-public).",
    )


def build_rejection_feedback(report: EvidenceReport) -> tuple[list[dict], list[dict]]:
    project_map = {p.project_name: p for p in report.projects}
    grouped: dict[tuple[str, str], list[ClaimResult]] = {}

    for r in report.results:
        if r.not_owned or "not_owned" in r.signals or r.verdict in (
            Verdict.INSUFFICIENT_EVIDENCE,
            Verdict.UNSUPPORTED,
            Verdict.CONTRADICTED,
        ):
            grouped.setdefault((r.project_name, r.claim_type), []).append(r)

    entries: list[dict] = []
    projects_with_not_owned_entry: set[str] = set()
    for (project_name, claim_type), items in grouped.items():
        proj = project_map.get(project_name)
        blocking_gate = bool(proj is not None and not proj.evidenced)
        action_type, dispute_category, summary, how_to_fix = _classify_group_action(
            project_name, claim_type, items, proj=proj
        )
        is_not_owned_group = any(c.not_owned or "not_owned" in c.signals for c in items)
        if is_not_owned_group:
            projects_with_not_owned_entry.add(project_name)
        entry = {
            "project_name": project_name,
            "claim_type": claim_type,
            "action_type": action_type,
            "dispute_category": dispute_category,
            "blocking_gate": blocking_gate,
            "count": len(items),
            "summary": summary,
            "how_to_fix": how_to_fix,
            "claims": [c.claim_text for c in items],
        }
        if proj is not None and proj.owner_matches_user is False:
            entry["commit_share"] = proj.commit_share
            entry["verdict_cap"] = proj.verdict_cap or Verdict.MODERATE.value
            entry["contribution_label"] = proj.contribution_label or "contribution to someone else's repo"
        entries.append(entry)

    for proj in report.projects:
        if proj.not_owned and proj.project_name not in projects_with_not_owned_entry:
            summary, how_to_fix = _format_not_owned_feedback(proj.project_name, proj)
            entries.append(
                {
                    "project_name": proj.project_name,
                    "claim_type": "feature",
                    "action_type": "link_repo",
                    "dispute_category": "DIFFERENT_ACCOUNT",
                    "blocking_gate": True,
                    "count": 1,
                    "summary": summary,
                    "how_to_fix": how_to_fix,
                    "commit_share": proj.commit_share,
                    "verdict_cap": proj.verdict_cap or Verdict.MODERATE.value,
                    "contribution_label": proj.contribution_label or "contribution to someone else's repo",
                    "claims": [],
                }
            )
            continue
        if not proj.evidenced and not proj.not_owned and (proj.project_name, "feature") not in grouped:
            if proj.repo is None:
                action_type = "dispute"
                dispute_category = "PRIVATE_REPO"
                how_to_fix = (
                    f"Link a public GitHub repo for '{proj.project_name}', or submit a PRIVATE_REPO "
                    f"(or CLIENT_WORK for company work) dispute explaining its architecture."
                )
            else:
                action_type = "dispute"
                dispute_category = "CHECKER_MISSED_CONTEXT"
                how_to_fix = (
                    f"Add tests/output files to '{proj.project_name}', or submit a CHECKER_MISSED_CONTEXT "
                    f"(or DIFFERENT_ACCOUNT if commits used another email) dispute."
                )
            gap_entry = {
                "project_name": proj.project_name,
                "claim_type": "feature",
                "action_type": action_type,
                "dispute_category": dispute_category,
                "blocking_gate": True,
                "count": 1,
                "summary": f"Project '{proj.project_name}' did not pass the evidence gate ({proj.evidenced_reason}).",
                "how_to_fix": how_to_fix,
                "claims": [],
            }
            if proj.owner_matches_user is False:
                gap_entry["commit_share"] = proj.commit_share
                gap_entry["verdict_cap"] = proj.verdict_cap or Verdict.MODERATE.value
                gap_entry["contribution_label"] = proj.contribution_label or "contribution to someone else's repo"
                gap_entry["how_to_fix"] = (
                    f"{how_to_fix} Note: claims on non-owned repos are capped at MODERATE "
                    f"and labeled 'contribution to someone else's repo'."
                )
            entries.append(gap_entry)

    entries.sort(
        key=lambda e: (
            0 if e["blocking_gate"] else 1,
            _CLAIM_PRIORITY.get(e["claim_type"], 9),
            _ACTION_PRIORITY.get(e["action_type"], 9),
            -e["count"],
            e["project_name"],
            e["claim_type"],
        )
    )
    return entries[:5], entries


def export_anonymized_candidates(db: Session) -> list[dict]:
    consented = (
        db.query(Candidate)
        .filter(
            Candidate.data_consent.is_(True),
            Candidate.consent_withdrawn_at.is_(None),
        )
        .all()
    )
    records: list[dict] = []
    for cand in consented:
        rep = (
            db.query(EvidenceReportRecord)
            .filter(EvidenceReportRecord.candidate_id == cand.id)
            .order_by(EvidenceReportRecord.id.desc())
            .first()
        )
        fits = (
            db.query(FitResultRecord)
            .filter(FitResultRecord.candidate_id == cand.id)
            .all()
        )
        sessions = (
            db.query(TestSessionRecord)
            .filter(TestSessionRecord.candidate_id == cand.id)
            .all()
        )
        records.append(
            {
                "evidence_gate_passed": rep.evidence_gate_passed if rep else None,
                "fit_scores": [
                    {
                        "startup_slug": f.startup_slug,
                        "overall": f.overall,
                        "domain_fit": f.domain_fit,
                        "skill_fit": f.skill_fit,
                        "weak_match": f.weak_match,
                    }
                    for f in fits
                ],
                "session_outcomes": [
                    {
                        "startup_slug": s.startup_slug,
                        "weak_match": s.weak_match,
                        "total": s.total,
                        "passed": s.passed,
                    }
                    for s in sessions
                ],
            }
        )
    return records


def _sanitize_pipeline_error(err: Exception, stage: str) -> str:
    if isinstance(err, genai_errors.APIError):
        return "Upstream AI service is temporarily unavailable. Please retry in a few moments."
    if isinstance(err, (httpx.HTTPError, TimeoutError)):
        return "Upstream repository lookup failed or timed out. Please retry shortly."
    if isinstance(err, ValueError) and "resume" in str(err).lower():
        return str(err)
    if stage == "extract":
        return "Could not extract readable text from the uploaded PDF."
    return f"Analysis could not complete during the '{stage}' stage. Please retry shortly."


def _verified_counts_path(candidate_id: str) -> Path:
    return candidate_cache_dir(candidate_id) / "github_verified_counts.json"


def _save_verified_baseline_counts(
    cdir: Path,
    github: GitHubProfile,
    has_candidate_emails: bool = False,
) -> None:
    if has_candidate_emails:
        return
    counts = {r.full_name: r.confirmed_email_commit_count for r in github.repos}
    (cdir / "github_verified_counts.json").write_text(json.dumps(counts), encoding="utf-8")


def _load_verified_baseline_counts(candidate_id: str) -> dict[str, int] | None:
    try:
        path = _verified_counts_path(candidate_id)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): int(v) for k, v in data.items()}
    except Exception:
        return None
    return None


def compute_dispute_gate(
    db: Session,
    candidate_id: str,
    evidence_gate_passed: bool,
) -> tuple[bool, list[DisputeRecord]]:
    accepted = (
        db.query(DisputeRecord)
        .filter(
            DisputeRecord.candidate_id == candidate_id,
            DisputeRecord.status == "accepted",
        )
        .order_by(DisputeRecord.created_at.asc())
        .all()
    )
    qualified = [
        d
        for d in accepted
        if d.followup_score is not None and d.followup_score >= settings.dispute_min_score
    ]
    gate_via_dispute = (not evidence_gate_passed) and (
        len(qualified) >= settings.min_accepted_disputes
    )
    return gate_via_dispute, qualified


def _split_candidate_emails(candidate: Candidate) -> tuple[list[str], list[str]]:
    verified = sorted(
        {
            e.strip().lower()
            for e in (candidate.verified_emails or [])
            if isinstance(e, str) and e.strip()
        }
    )
    cand_confirmed = sorted(
        {
            e.strip().lower()
            for e in (candidate.candidate_confirmed_emails or [])
            if isinstance(e, str) and e.strip() and e.strip().lower() not in verified
        }
    )
    return verified, cand_confirmed


def build_email_attribution_payload(
    candidate: Candidate,
    gh_rec: GitHubProfileRecord | None,
) -> dict:
    verified, cand_confirmed = _split_candidate_emails(candidate)
    labels = {e: "github-verified" for e in verified}
    for e in cand_confirmed:
        labels[e] = "candidate-confirmed"

    baseline = _load_verified_baseline_counts(candidate.id)
    commits_by_repo: dict[str, dict] = {}
    if gh_rec is not None and isinstance(gh_rec.profile_data, dict):
        for repo in gh_rec.profile_data.get("repos", []):
            if not isinstance(repo, dict):
                continue
            full_name = repo.get("full_name")
            if not full_name:
                continue
            owner_matches_user = bool(repo.get("owner_matches_user"))
            linked_count = int(repo.get("github_linked_commit_count", 0) or 0)
            total_commits = int(repo.get("total_commit_count", 0) or 0)
            repo_share = (
                round(linked_count / total_commits, 6)
                if total_commits > 0
                else float(repo.get("commit_share", 0.0) or 0.0)
            )
            gv_raw = int(repo.get("confirmed_email_commit_count", 0) or 0)

            if "candidate_confirmed_commit_count" in repo:
                gv_count = gv_raw
                cc_raw = int(repo.get("candidate_confirmed_commit_count", 0) or 0)
                cc_count = cc_raw if owner_matches_user else 0
            else:
                cnt = gv_raw
                if not owner_matches_user:
                    gv_count = min(cnt, baseline.get(full_name, cnt)) if baseline is not None else cnt
                    cc_count = 0
                elif baseline is not None and verified:
                    gv_count = min(cnt, baseline.get(full_name, 0))
                    cc_count = max(0, cnt - gv_count)
                elif cand_confirmed and not verified:
                    gv_count = 0
                    cc_count = cnt
                elif cand_confirmed and verified:
                    gv_count = baseline.get(full_name, 0) if baseline is not None else 0
                    cc_count = max(0, cnt - gv_count)
                else:
                    gv_count = cnt
                    cc_count = 0

            total_cnt = gv_count + cc_count
            if total_cnt <= 0:
                continue

            if cc_count > 0 and gv_count > 0:
                source = "github-verified + candidate-confirmed"
            elif cc_count > 0:
                source = "candidate-confirmed"
            else:
                source = "github-verified"

            commits_by_repo[full_name] = {
                "count": total_cnt,
                "source": source,
                "owner_matches_user": owner_matches_user,
                "github_linked_count": linked_count,
                "total_commit_count": total_commits,
                "commit_share": repo_share,
                "github_verified_count": gv_count,
                "candidate_confirmed_count": cc_count,
            }

    return {
        "github_verified": verified,
        "candidate_confirmed": cand_confirmed,
        "labels": labels,
        "commits_by_repo": commits_by_repo,
    }


def _normalize_serialized_tags(raw_tags: list | None, top_source: str) -> list[dict]:
    normalized: list[dict] = []
    for entry in raw_tags or []:
        if not isinstance(entry, dict):
            continue
        dom = entry.get("domain")
        if not isinstance(dom, str) or not dom.strip():
            continue
        src = normalize_tag_source(entry.get("source") or top_source)
        normalized.append(
            {
                "domain": dom.strip(),
                "evidence": list(entry.get("evidence") or []),
                "source": src,
                "label": src,
                "verified": src != "candidate-corrected, unverified",
            }
        )
    return normalized


def resolve_candidate_project_repo(
    db: Session,
    candidate_id: str,
    project_name: str,
    gh_rec: GitHubProfileRecord | None = None,
) -> tuple[str | None, str | None, RepoEvidence | None]:
    target_key = (project_name or "").strip().lower()
    if not target_key:
        return None, None, None

    if gh_rec is None:
        gh_rec = (
            db.query(GitHubProfileRecord)
            .filter(GitHubProfileRecord.candidate_id == candidate_id)
            .order_by(GitHubProfileRecord.id.desc())
            .first()
        )
    repo_by_full: dict[str, RepoEvidence] = {}
    repo_by_key: dict[str, RepoEvidence] = {}
    if gh_rec is not None and isinstance(gh_rec.profile_data, dict):
        try:
            gh_profile = GitHubProfile.model_validate(gh_rec.profile_data)
            for repo in gh_profile.repos:
                repo_by_full[repo.full_name.strip().lower()] = repo
                repo_by_key[repo.full_name.strip().lower()] = repo
                url_key = _parse_github_repo_key(repo.url)
                if url_key:
                    repo_by_key[url_key] = repo
        except (ValidationError, ValueError):
            pass

    canon_name: str | None = None
    matched_repo_name: str | None = None
    matched_repo: RepoEvidence | None = None

    tag_rows = (
        db.query(ProjectDomainTagRecord)
        .filter(ProjectDomainTagRecord.candidate_id == candidate_id)
        .all()
    )
    for rec in tag_rows:
        if rec.project_name.strip().lower() == target_key:
            canon_name = rec.project_name
            matched_repo_name = rec.matched_repo
            break

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate_id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec and isinstance(rep_rec.report_data, dict):
        for ps in rep_rec.report_data.get("projects", []):
            if isinstance(ps, dict) and str(ps.get("project_name", "")).strip().lower() == target_key:
                canon_name = canon_name or str(ps["project_name"])
                matched_repo_name = matched_repo_name or ps.get("repo")
                break
        if matched_repo_name is None:
            for item in rep_rec.report_data.get("results", []):
                if isinstance(item, dict) and str(item.get("project_name", "")).strip().lower() == target_key:
                    canon_name = canon_name or str(item["project_name"])
                    matched_repo_name = matched_repo_name or item.get("matched_repo")
                    if matched_repo_name:
                        break

    if matched_repo_name:
        matched_repo = repo_by_full.get(matched_repo_name.strip().lower())

    if canon_name is None or matched_repo is None:
        res_rec = (
            db.query(ResumeProfileRecord)
            .filter(ResumeProfileRecord.candidate_id == candidate_id)
            .order_by(ResumeProfileRecord.id.desc())
            .first()
        )
        if res_rec and isinstance(res_rec.parsed_profile, dict):
            try:
                resume = ResumeProfile.model_validate(res_rec.parsed_profile)
                for p in resume.projects:
                    if p.name.strip().lower() == target_key:
                        canon_name = canon_name or p.name
                        if matched_repo is None and repo_by_key:
                            matched_repo = _match_linked_repo(p.links, repo_by_key)
                            if matched_repo is not None:
                                matched_repo_name = matched_repo.full_name
                        break
            except (ValidationError, ValueError):
                pass

    return canon_name, matched_repo_name, matched_repo


def build_founder_disclosure(
    db: Session,
    candidate: Candidate,
    report: EvidenceReport | None,
    gh_rec: GitHubProfileRecord | None,
    fit_rec: FitResultRecord | None = None,
) -> dict:
    verified_projects = (
        [p.project_name for p in report.projects if p.evidenced]
        if report is not None
        else []
    )
    disputes = (
        db.query(DisputeRecord)
        .filter(DisputeRecord.candidate_id == candidate.id)
        .order_by(DisputeRecord.created_at.asc())
        .all()
    )
    disputed_projects = [
        {
            "dispute_id": d.id,
            "project_name": d.project_name,
            "category": d.category,
            "status": d.status,
            "label": "self-reported, not verified by public code",
            "verified": False,
            "explanation": d.explanation,
            "links": d.links or [],
            "claimed_emails": d.claimed_emails or [],
            "claimed_email_source": "candidate-confirmed" if d.claimed_emails else None,
            "followup_score": d.followup_score,
        }
        for d in disputes
    ]

    tag_rows = (
        db.query(ProjectDomainTagRecord)
        .filter(ProjectDomainTagRecord.candidate_id == candidate.id)
        .order_by(ProjectDomainTagRecord.id.asc())
        .all()
    )
    project_domain_tags: list[dict] = []
    tag_source_by_proj: dict[str, str] = {}
    for row in tag_rows:
        src = normalize_tag_source(row.source)
        tag_source_by_proj[row.project_name.strip().lower()] = src
        project_domain_tags.append(
            {
                "project_name": row.project_name,
                "matched_repo": row.matched_repo,
                "domains": list(row.domains or []),
                "tags": _normalize_serialized_tags(row.tags, src),
                "source": src,
                "label": src,
                "model": row.model,
                "prompt_version": row.prompt_version,
            }
        )

    domain_weights: dict[str, dict] = {}
    if fit_rec is not None and isinstance(fit_rec.fit_data, dict):
        raw_weights = fit_rec.fit_data.get("project_domain_weights") or {}
        row_domains_by_proj = {
            row.project_name.strip().lower(): list(row.domains or [])
            for row in tag_rows
        }
        if isinstance(raw_weights, dict):
            for proj_key_raw, info in raw_weights.items():
                if not isinstance(info, dict):
                    continue
                pname = str(info.get("project_name") or proj_key_raw)
                pkey_low = pname.strip().lower()
                src = tag_source_by_proj.get(pkey_low, "llm-tagged")
                claimed_domains = list(info.get("domains") or []) or row_domains_by_proj.get(pkey_low, [])
                domain_weights[pname] = {
                    "project_name": pname,
                    "domains": claimed_domains,
                    "effective_domains": list(info.get("domains") or []),
                    "relation": info.get("relation"),
                    "weight": info.get("weight"),
                    "source": src,
                    "label": src,
                    "verified": src != "candidate-corrected, unverified",
                }

    return {
        "verified_projects": verified_projects,
        "disputed_projects": disputed_projects,
        "email_attribution": build_email_attribution_payload(candidate, gh_rec),
        "project_domain_tags": project_domain_tags,
        "domain_weights": domain_weights,
    }


def rerun_github_attribution(db: Session, candidate: Candidate) -> GitHubProfile:
    resume_rec = (
        db.query(ResumeProfileRecord)
        .filter(ResumeProfileRecord.candidate_id == candidate.id)
        .order_by(ResumeProfileRecord.id.desc())
        .first()
    )
    links: list[str] = []
    if resume_rec is not None and isinstance(resume_rec.parsed_profile, dict):
        try:
            links = _collect_resume_links(ResumeProfile.model_validate(resume_rec.parsed_profile))
        except (ValidationError, ValueError):
            links = []

    cdir = candidate_cache_dir(candidate.id)
    cdir.mkdir(parents=True, exist_ok=True)
    if _load_verified_baseline_counts(candidate.id) is None:
        prev_gh = (
            db.query(GitHubProfileRecord)
            .filter(GitHubProfileRecord.candidate_id == candidate.id)
            .order_by(GitHubProfileRecord.id.desc())
            .first()
        )
        if prev_gh is not None and isinstance(prev_gh.profile_data, dict):
            try:
                _save_verified_baseline_counts(
                    cdir,
                    GitHubProfile.model_validate(prev_gh.profile_data),
                    has_candidate_emails=False,
                )
            except (ValidationError, ValueError):
                pass

    verified, cand_confirmed = _split_candidate_emails(candidate)
    github = analyze_github(
        candidate.github_username,
        links,
        confirmed_emails=verified,
        candidate_confirmed_emails=cand_confirmed,
    )
    (cdir / "github.json").write_text(github.model_dump_json(indent=2), encoding="utf-8")
    db.add(
        GitHubProfileRecord(
            candidate_id=candidate.id,
            username=github.username,
            profile_data=github.model_dump(),
        )
    )
    db.commit()
    return github


def _effective_verified_domains(row: ProjectDomainTagRecord) -> list[str]:
    top_src = normalize_tag_source(row.source)
    if top_src == "candidate-corrected, unverified":
        return []
    raw_tags = row.tags if isinstance(row.tags, list) else []
    if raw_tags:
        verified: list[str] = []
        for entry in raw_tags:
            if not isinstance(entry, dict):
                continue
            dom = entry.get("domain")
            src = normalize_tag_source(entry.get("source") or top_src)
            if isinstance(dom, str) and dom.strip() and src != "candidate-corrected, unverified":
                verified.append(dom.strip())
        return verified
    return list(row.domains or [])


def load_candidate_project_domains(db: Session, candidate_id: str) -> dict[str, list[str]]:
    rows = (
        db.query(ProjectDomainTagRecord)
        .filter(ProjectDomainTagRecord.candidate_id == candidate_id)
        .order_by(ProjectDomainTagRecord.id.asc())
        .all()
    )
    return {r.project_name: _effective_verified_domains(r) for r in rows}


def serialize_project_domain_records(
    db: Session,
    candidate_id: str,
    gh_rec: GitHubProfileRecord | None = None,
) -> list[dict]:
    rows = (
        db.query(ProjectDomainTagRecord)
        .filter(ProjectDomainTagRecord.candidate_id == candidate_id)
        .order_by(ProjectDomainTagRecord.id.asc())
        .all()
    )
    repo_by_full: dict[str, RepoEvidence] = {}
    if gh_rec is None and rows:
        gh_rec = (
            db.query(GitHubProfileRecord)
            .filter(GitHubProfileRecord.candidate_id == candidate_id)
            .order_by(GitHubProfileRecord.id.desc())
            .first()
        )
    if gh_rec is not None and isinstance(gh_rec.profile_data, dict):
        try:
            gh_profile = GitHubProfile.model_validate(gh_rec.profile_data)
            for repo in gh_profile.repos:
                repo_by_full[repo.full_name.strip().lower()] = repo
        except (ValidationError, ValueError):
            pass

    out: list[dict] = []
    for r in rows:
        src = normalize_tag_source(r.source)
        repo_obj = repo_by_full.get(r.matched_repo.strip().lower()) if r.matched_repo else None
        out.append(
            {
                "project_name": r.project_name,
                "matched_repo": r.matched_repo,
                "domains": list(r.domains or []),
                "tags": _normalize_serialized_tags(r.tags, src),
                "source": src,
                "label": src,
                "llm_domains": list(r.llm_domains or []),
                "model": r.model,
                "prompt_version": r.prompt_version,
                "available_evidence": repo_evidence_options(repo_obj),
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
        )
    return out


def _fit_context_fingerprint(
    report: EvidenceReport,
    interest_domains: list[str],
    project_domains: dict[str, list[str]],
) -> str:
    payload = {
        "report_created": report.created_at,
        "verified": [
            (r.project_name, r.claim_text, r.verdict.value)
            for r in report.results
            if r.verdict in (Verdict.STRONG, Verdict.MODERATE)
        ],
        "interests": list(interest_domains or []),
        "project_domains": {k: list(v) for k, v in sorted((project_domains or {}).items())},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def _clear_fit_cache_files(cdir: Path) -> None:
    if not cdir.exists():
        return
    for old_fit in cdir.glob("fit_*.json"):
        try:
            old_fit.unlink()
        except OSError:
            pass


def _persist_fit_results(
    db: Session,
    candidate_id: str,
    report: EvidenceReport,
    interest_domains: list[str],
    project_domains: dict[str, list[str]],
) -> list[FitResultRecord]:
    cdir = candidate_cache_dir(candidate_id)
    cdir.mkdir(parents=True, exist_ok=True)

    all_startups = load_all_startups()
    shortlisted = shortlist_startups(
        candidate_interests=interest_domains,
        verified_claims=report,
        startups=all_startups,
        n=settings.fit_shortlist_limit,
    )
    shortlist_meta = [
        {
            "shortlist_rank": item["shortlist_rank"],
            "startup_slug": item["startup_slug"],
            "name": item["name"],
            "domain": item["domain"],
            "score": item["score"],
            "domain_score": item["domain_score"],
            "tech_score": item["tech_score"],
            "domain_relation": item["domain_relation"],
            "in_interests": item["in_interests"],
            "matched_dependencies": item["matched_dependencies"],
            "matched_languages": item["matched_languages"],
            "reasons": item["reasons"],
            "reason": item["reason"],
        }
        for item in shortlisted
    ]
    (cdir / "shortlist.json").write_text(
        json.dumps(
            {
                "total_startups": len(all_startups),
                "shortlist_limit": settings.fit_shortlist_limit,
                "shortlisted_count": len(shortlist_meta),
                "items": shortlist_meta,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    ctx_fp = _fit_context_fingerprint(report, interest_domains, project_domains)
    scored_pairs: list[tuple[StartupProfile, FitResult]] = []
    for item in shortlisted:
        startup = item["startup"]
        fit = score_fit(
            report,
            startup,
            interest_domains=interest_domains,
            project_domains=project_domains,
        )
        scored_pairs.append((startup, fit))

    # Perform DB delete + insert atomically AFTER all LLM calls complete so SQLite stays unlocked.
    _clear_fit_cache_files(cdir)
    db.query(FitResultRecord).filter(FitResultRecord.candidate_id == candidate_id).delete()
    created: list[FitResultRecord] = []
    for startup, fit in scored_pairs:
        (cdir / f"fit_{startup.slug}.json").write_text(
            json.dumps({"fingerprint": ctx_fp, "fit": fit.model_dump()}, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        rec = FitResultRecord(
            candidate_id=candidate_id,
            startup_slug=startup.slug,
            domain_fit=fit.domain_fit,
            skill_fit=fit.skill_fit,
            overall=fit.overall,
            weak_match=fit.weak_match,
            fit_data=fit.model_dump(),
            model=fit.model,
            prompt_version=fit.prompt_version,
        )
        db.add(rec)
        created.append(rec)
    db.commit()
    return created


class OnDemandFitQuotaError(RuntimeError):
    """Raised when a candidate exceeds the daily uncached on-demand fit scoring quota."""


def score_startup_on_demand(
    db: Session,
    candidate: Candidate,
    startup: StartupProfile,
) -> tuple[FitResultRecord, FitResult, bool]:
    """Return cached FitResultRecord or compute score_fit on demand (capped daily) and cache it."""
    existing = (
        db.query(FitResultRecord)
        .filter(
            FitResultRecord.candidate_id == candidate.id,
            FitResultRecord.startup_slug == startup.slug,
        )
        .order_by(FitResultRecord.id.desc())
        .first()
    )
    interest_domains = list(candidate.interest_domains or [])
    if existing is not None:
        fit = FitResult.model_validate(existing.fit_data)
        if fit.ranking_score is None:
            fit = apply_startup_interest_ranking(fit, startup, interest_domains)
        return existing, fit, True

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec is None:
        raise ValueError("No evidence report found for candidate; run analysis first.")

    report = EvidenceReport.model_validate(rep_rec.report_data)
    project_domains = load_candidate_project_domains(db, candidate.id)
    ctx_fp = _fit_context_fingerprint(report, interest_domains, project_domains)

    cdir = candidate_cache_dir(candidate.id)
    cdir.mkdir(parents=True, exist_ok=True)
    fit_cache_path = cdir / f"fit_{startup.slug}.json"
    fit: FitResult | None = None
    file_cache_hit = False

    if fit_cache_path.exists():
        try:
            raw_cached = json.loads(fit_cache_path.read_text(encoding="utf-8"))
            if isinstance(raw_cached, dict) and raw_cached.get("fingerprint") == ctx_fp and isinstance(raw_cached.get("fit"), dict):
                fit = FitResult.model_validate(raw_cached["fit"])
                file_cache_hit = True
        except (OSError, ValidationError, ValueError):
            fit = None

    if fit is None:
        cutoff = utcnow() - timedelta(days=1)
        used_today = (
            db.query(OnDemandFitRecord)
            .filter(
                OnDemandFitRecord.candidate_id == candidate.id,
                OnDemandFitRecord.created_at >= cutoff,
            )
            .count()
        )
        if used_today >= settings.max_on_demand_fit_per_day:
            raise OnDemandFitQuotaError(
                f"Daily on-demand fit scoring limit reached ({settings.max_on_demand_fit_per_day} per 24h). "
                "Previously scored startups remain cached."
            )

        with scoped_llm_cache_dir(cdir / "llm"), scoped_llm_stage("fit_on_demand"):
            fit = score_fit(
                report,
                startup,
                interest_domains=interest_domains,
                project_domains=project_domains,
            )
            fit_cache_path.write_text(
                json.dumps({"fingerprint": ctx_fp, "fit": fit.model_dump()}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
        db.add(
            OnDemandFitRecord(
                candidate_id=candidate.id,
                startup_slug=startup.slug,
            )
        )

    rec = FitResultRecord(
        candidate_id=candidate.id,
        startup_slug=startup.slug,
        domain_fit=fit.domain_fit,
        skill_fit=fit.skill_fit,
        overall=fit.overall,
        weak_match=fit.weak_match,
        fit_data=fit.model_dump(),
        model=fit.model,
        prompt_version=fit.prompt_version,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec, fit, file_cache_hit


def rescore_candidate_fit(db: Session, candidate: Candidate) -> list[FitResultRecord]:
    if candidate.analysis_status in ("queued", "running"):
        return []
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec is None:
        return []
    report = EvidenceReport.model_validate(rep_rec.report_data)
    interest_domains = list(candidate.interest_domains or [])
    project_domains = load_candidate_project_domains(db, candidate.id)
    cdir = candidate_cache_dir(candidate.id)
    with scoped_llm_cache_dir(cdir / "llm"):
        return _persist_fit_results(db, candidate.id, report, interest_domains, project_domains)


def mark_interrupted_analyses(session_factory=None) -> int:
    sf = session_factory or SessionLocal
    db: Session = sf()
    try:
        stuck = (
            db.query(Candidate)
            .filter(Candidate.analysis_status.in_(("queued", "running")))
            .all()
        )
        if not stuck:
            return 0
        now = utcnow()
        for cand in stuck:
            cand.analysis_status = "failed"
            cand.failing_stage = "interrupted"
            cand.analysis_error = "Analysis was interrupted during server restart. Please retry uploading your resume."
            cand.analysis_updated_at = now
        db.commit()
        return len(stuck)
    finally:
        db.close()


def run_analysis(
    candidate_id: str,
    pdf_bytes: bytes | None = None,
    session_factory=None,
    use_stage_cache: bool = True,
) -> None:
    sf = session_factory or SessionLocal
    db: Session = sf()
    stage = "extract"
    try:
        candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
        if candidate is None:
            return

        candidate.analysis_status = "running"
        candidate.failing_stage = None
        candidate.analysis_error = None
        candidate.analysis_updated_at = utcnow()
        db.commit()

        _clear_prior_analysis_rows(db, candidate_id)
        cdir = candidate_cache_dir(candidate_id)
        cdir.mkdir(parents=True, exist_ok=True)
        cand_llm_dir = cdir / "llm"
        allow_shared_read = use_stage_cache and not is_production_env()
        analysis_t0 = time.monotonic()

        stage = "extract"
        stage_t0 = time.monotonic()
        raw_text = ""
        resume: ResumeProfile | None = None
        if pdf_bytes is not None and len(pdf_bytes) > 0:
            (cdir / "resume.pdf").write_bytes(pdf_bytes)
            raw_text = _extract_from_bytes(pdf_bytes)
            (cdir / "raw_text.txt").write_text(raw_text, encoding="utf-8")
            is_valid_resume, resume_err = validate_is_resume_text(raw_text)
            if not is_valid_resume:
                raise ValueError(resume_err)
        elif (cdir / "raw_text.txt").exists():
            raw_text = (cdir / "raw_text.txt").read_text(encoding="utf-8")
            is_valid_resume, resume_err = validate_is_resume_text(raw_text)
            if not is_valid_resume:
                raise ValueError(resume_err)
        elif (cdir / "resume.pdf").exists():
            raw_text = _extract_from_bytes((cdir / "resume.pdf").read_bytes())
            (cdir / "raw_text.txt").write_text(raw_text, encoding="utf-8")
            is_valid_resume, resume_err = validate_is_resume_text(raw_text)
            if not is_valid_resume:
                raise ValueError(resume_err)
        elif (cdir / "resume.json").exists():
            resume = ResumeProfile.model_validate_json((cdir / "resume.json").read_text(encoding="utf-8"))
            raw_text = f"{resume.name}\n" + "\n".join(f"{e.role} at {e.company}" for e in resume.experience) + "\n" + "\n".join(p.name for p in resume.projects)
            (cdir / "raw_text.txt").write_text(raw_text, encoding="utf-8")
        else:
            raise ValueError("No resume PDF or text found to analyze.")

        with scoped_llm_cache_dir(cand_llm_dir):
            record_telemetry_event({"kind": "stage_end", "stage": "extract", "elapsed_s": round(time.monotonic() - stage_t0, 4)})
            stage = "parse"
            stage_t0 = time.monotonic()
            parsed_cache = _parsed_cache_path(raw_text)
            if resume is None and (cdir / "resume.json").exists() and allow_shared_read:
                try:
                    resume = ResumeProfile.model_validate_json((cdir / "resume.json").read_text(encoding="utf-8"))
                except (ValidationError, ValueError):
                    resume = None
            if resume is None and allow_shared_read and parsed_cache.exists():
                try:
                    resume = ResumeProfile.model_validate_json(parsed_cache.read_text(encoding="utf-8"))
                except (ValidationError, ValueError):
                    resume = None
            if resume is None:
                with scoped_llm_stage("parse"), scoped_llm_call_counter() as parse_ctr:
                    resume = parse_resume(raw_text)
                parse_calls = parse_ctr["misses"] or parse_ctr["total"] or 1
            else:
                parse_calls = 0

            (cdir / "resume.json").write_text(resume.model_dump_json(indent=2), encoding="utf-8")

            # Guard against documents with 0 engineering projects and 0 code/tech claims
            tech_claims = [
                c for e in resume.experience for c in e.claims if c.type in ("technology", "feature", "deployment")
            ] + [
                c for p in resume.projects for c in p.claims if c.type in ("technology", "feature", "deployment")
            ]
            if len(resume.projects) == 0 and len(tech_claims) == 0:
                raise ValueError(
                    "The uploaded document does not contain verifiable engineering projects or software claims. Please upload a technical resume detailing software you have designed, built, or deployed."
                )

            (cdir / "resume.json").write_text(resume.model_dump_json(indent=2), encoding="utf-8")
            db.add(
                ResumeProfileRecord(
                    candidate_id=candidate_id,
                    raw_text=raw_text,
                    parsed_profile=resume.model_dump(),
                    model=settings.gemini_model,
                    prompt_version=RESUME_PROMPT_VERSION,
                )
            )
            db.commit()
            record_telemetry_event({"kind": "stage_end", "stage": "parse", "model": settings.gemini_model, "llm_calls": parse_calls, "elapsed_s": round(time.monotonic() - stage_t0, 4)})

            stage = "github"
            stage_t0 = time.monotonic()
            links = _collect_resume_links(resume)
            verified_emails, cand_confirmed_emails = _split_candidate_emails(candidate)

            gh_cache = _github_cache_path(
                candidate.github_username,
                links,
                verified_emails,
                cand_confirmed_emails,
            )
            github: GitHubProfile | None = None
            if allow_shared_read and gh_cache.exists():
                try:
                    github = GitHubProfile.model_validate_json(gh_cache.read_text(encoding="utf-8"))
                except (ValidationError, ValueError):
                    github = None
            if github is None:
                github = analyze_github(
                    candidate.github_username,
                    links,
                    confirmed_emails=verified_emails,
                    candidate_confirmed_emails=cand_confirmed_emails,
                )

            (cdir / "github.json").write_text(github.model_dump_json(indent=2), encoding="utf-8")
            _save_verified_baseline_counts(cdir, github, has_candidate_emails=bool(cand_confirmed_emails))
            db.add(
                GitHubProfileRecord(
                    candidate_id=candidate_id,
                    username=github.username,
                    profile_data=github.model_dump(),
                )
            )
            db.commit()
            record_telemetry_event({"kind": "stage_end", "stage": "github", "elapsed_s": round(time.monotonic() - stage_t0, 4)})

            stage = "evidence"
            stage_t0 = time.monotonic()
            rep_cache = _report_cache_path(resume, github)
            report: EvidenceReport | None = None
            if allow_shared_read and rep_cache.exists():
                try:
                    report = EvidenceReport.model_validate_json(rep_cache.read_text(encoding="utf-8"))
                except (ValidationError, ValueError):
                    report = None
            if report is None:
                with scoped_llm_stage("evidence"), scoped_llm_call_counter() as ev_ctr:
                    report = check_resume(resume, github)
                evidence_calls = ev_ctr["misses"] if ev_ctr["total"] else report.llm_calls
            else:
                evidence_calls = 0
            report = apply_repo_ownership_gate(report, github)

            (cdir / "report.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
            db.add(
                EvidenceReportRecord(
                    candidate_id=candidate_id,
                    report_data=report.model_dump(),
                    evidence_gate_passed=report.evidence_gate_passed,
                    model=report.model,
                    prompt_version=report.prompt_version,
                )
            )
            db.commit()
            record_telemetry_event({"kind": "stage_end", "stage": "evidence", "model": report.model, "llm_calls": evidence_calls, "fetch_file_calls": report.fetch_file_calls, "elapsed_s": round(time.monotonic() - stage_t0, 4)})

            stage = "domains"
            stage_t0 = time.monotonic()
            tag_cache = _domain_tags_cache_path(resume, github)
            tag_result: DomainTaggingResult | None = None
            if allow_shared_read and tag_cache.exists():
                try:
                    tag_result = DomainTaggingResult.model_validate_json(
                        tag_cache.read_text(encoding="utf-8")
                    )
                except (ValidationError, ValueError):
                    tag_result = None
            if tag_result is None:
                with scoped_llm_stage("domains"), scoped_llm_call_counter() as dom_ctr:
                    tag_result = tag_project_domains(resume, github)
                domain_calls = dom_ctr["misses"] if dom_ctr["total"] else tag_result.llm_calls
            else:
                domain_calls = 0

            (cdir / "project_domains.json").write_text(
                tag_result.model_dump_json(indent=2), encoding="utf-8"
            )
            project_domains_map: dict[str, list[str]] = {}
            for assign in tag_result.projects:
                project_domains_map[assign.project_name] = list(assign.domains)
                db.add(
                    ProjectDomainTagRecord(
                        candidate_id=candidate_id,
                        project_name=assign.project_name,
                        matched_repo=assign.matched_repo,
                        domains=list(assign.domains),
                        tags=[t.model_dump() for t in assign.tags],
                        source="llm-tagged",
                        llm_domains=list(assign.domains),
                        model=assign.model or tag_result.model,
                        prompt_version=assign.prompt_version or tag_result.prompt_version,
                    )
                )
            db.commit()
            record_telemetry_event({"kind": "stage_end", "stage": "domains", "model": tag_result.model, "llm_calls": domain_calls, "elapsed_s": round(time.monotonic() - stage_t0, 4)})

            stage = "fit"
            stage_t0 = time.monotonic()
            db.refresh(candidate)
            with scoped_llm_stage("fit"), scoped_llm_call_counter() as fit_ctr:
                fit_rows = _persist_fit_results(
                    db,
                    candidate_id,
                    report,
                    list(candidate.interest_domains or []),
                    project_domains_map,
                )
            fit_reported_calls = sum((r.fit_data or {}).get("llm_calls", 0) for r in fit_rows)
            fit_calls = fit_ctr["misses"] if fit_ctr["total"] else fit_reported_calls
            total_llm_calls = parse_calls + evidence_calls + domain_calls + fit_calls
            total_startups = len(load_all_startups())
            upload_summary = {
                "candidate_id": candidate_id,
                "total_startups": total_startups,
                "shortlisted_startups": len(fit_rows),
                "parse": parse_calls,
                "evidence": evidence_calls,
                "domains": domain_calls,
                "fit": fit_calls,
                "total": total_llm_calls,
            }
            (cdir / "upload_summary.json").write_text(
                json.dumps(upload_summary, indent=2), encoding="utf-8"
            )
            print(
                f"[Upload LLM Calls] candidate={candidate_id} total_startups={total_startups} "
                f"shortlisted={len(fit_rows)} | parse={parse_calls} evidence={evidence_calls} "
                f"domains={domain_calls} fit={fit_calls} total={total_llm_calls}",
                flush=True,
            )
            logger.info(
                "Upload LLM calls candidate=%s total_startups=%s shortlisted=%s parse=%s evidence=%s domains=%s fit=%s total=%s",
                candidate_id,
                total_startups,
                len(fit_rows),
                parse_calls,
                evidence_calls,
                domain_calls,
                fit_calls,
                total_llm_calls,
            )
            record_telemetry_event({"kind": "stage_end", "stage": "fit", "model": settings.gemini_model, "llm_calls": fit_calls, "elapsed_s": round(time.monotonic() - stage_t0, 4)})
            record_telemetry_event({"kind": "analysis_total", "stage": "analysis", "elapsed_s": round(time.monotonic() - analysis_t0, 4), **upload_summary})

        candidate.analysis_status = "done"
        candidate.failing_stage = None
        candidate.analysis_error = None
        candidate.analysis_updated_at = utcnow()
        db.commit()
    except Exception as err:
        db.rollback()
        logger.warning("Analysis failed for candidate_id=%s at stage=%s: %s", candidate_id, stage, type(err).__name__)
        candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
        if candidate is not None:
            candidate.analysis_status = "failed"
            candidate.failing_stage = stage
            candidate.analysis_error = _sanitize_pipeline_error(err, stage)
            candidate.analysis_updated_at = utcnow()
            db.commit()
    finally:
        db.close()
