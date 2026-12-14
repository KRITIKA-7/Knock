import json
import logging
from typing import Any
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Response, UploadFile
from google.genai import errors as genai_errors
import httpx
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from backend.app.config import settings
from backend.app.database import get_db
from backend.app.models import (
    Candidate,
    DisputeRecord,
    EvidenceReportRecord,
    FitResultRecord,
    GitHubProfileRecord,
    OutreachDraftRecord,
    ProjectDomainTagRecord,
    ProofCardRecord,
    ResumeProfileRecord,
    TestSessionRecord,
    UnlockRecord,
    utcnow,
)
from backend.app.schemas import (
    CandidateCreate,
    CandidateInterestsUpdate,
    ConsentUpdate,
    DisputeAnswerSubmit,
    DisputeCreate,
    EvidenceReport,
    FitResult,
    GitHubProfile,
    ProjectDomainsUpdate,
    ProofCardCreate,
    ResumeProfile,
)
from backend.app.services.answer_scorer import _validate_answer_length
from backend.app.services.auth import (
    candidate_public_payload,
    clear_session_cookie,
    require_authenticated_candidate,
    require_owned_candidate,
)
from backend.app.services.dispute_service import (
    PROMPT_VERSION as DISPUTE_PROMPT_VERSION,
    generate_dispute_question,
    score_dispute_answer,
)
from backend.app.services.domain_tagger import (
    PROMPT_VERSION as DOMAIN_TAGGER_PROMPT_VERSION,
    repo_evidence_options,
    repo_has_domain_facts,
    validate_domain_evidence_item,
)
from backend.app.services.domain_taxonomy import (
    compute_in_domain_summary,
    find_matching_domain_indicators,
    get_domain_indicators,
    get_domain_map,
    get_selectable_domain_slugs,
    get_selectable_domains,
)
from backend.app.services.fit_scorer import apply_startup_interest_ranking
from backend.app.services.knock_filters import (
    build_fallback_outreach_draft,
    build_founder_inbox_preview,
    evaluate_knock_eligibility,
    get_startup_facts,
)
from backend.app.services.llm_client import (
    record_telemetry_event,
    scoped_llm_cache_dir,
    scoped_llm_cache_read,
    scoped_llm_stage,
)
from backend.app.services.outreach_drafter import (
    OutreachValidationError,
    build_copy_ready_text,
    build_mailto_link,
    count_words,
    draft_outreach,
)
from backend.app.services import pipeline as pipeline_svc
from backend.app.services.pipeline import (
    GITHUB_USERNAME_PATTERN,
    build_email_attribution_payload,
    build_founder_disclosure,
    build_rejection_feedback,
    candidate_cache_dir,
    compute_dispute_gate,
    delete_candidate_cache,
    load_all_startups,
    load_candidate_project_domains,
    load_startup_profile,
    rescore_candidate_fit,
    resolve_candidate_project_repo,
    rerun_github_attribution,
    run_analysis,
    serialize_project_domain_records,
)
from backend.app.services.shortlist import shortlist_startups
from backend.app.services.proof_cards import (
    build_proof_card_snapshot,
    compute_expiry_time,
    compute_preview_digest,
    generate_proof_token,
    serialize_proof_card_meta,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/candidates", tags=["candidates"])

_DISPUTE_RETRY_DETAIL = "Upstream dispute service is temporarily unavailable. Please retry in a few moments."


def _collect_project_claims(db: Session, candidate_id: str, project_name: str) -> list[str]:
    target = project_name.strip().lower()
    claims: list[str] = []
    seen: set[str] = set()

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate_id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec and isinstance(rep_rec.report_data, dict):
        for item in rep_rec.report_data.get("results", []):
            if not isinstance(item, dict):
                continue
            pname = str(item.get("project_name", "")).strip().lower()
            ctext = str(item.get("claim_text", "")).strip()
            if pname == target and ctext and ctext not in seen:
                seen.add(ctext)
                claims.append(ctext)

    res_rec = (
        db.query(ResumeProfileRecord)
        .filter(ResumeProfileRecord.candidate_id == candidate_id)
        .order_by(ResumeProfileRecord.id.desc())
        .first()
    )
    if res_rec and isinstance(res_rec.parsed_profile, dict):
        profile = res_rec.parsed_profile
        for proj in profile.get("projects", []):
            if isinstance(proj, dict) and str(proj.get("name", "")).strip().lower() == target:
                for cl in proj.get("claims", []):
                    ctext = str(cl.get("text", "")).strip() if isinstance(cl, dict) else ""
                    if ctext and ctext not in seen:
                        seen.add(ctext)
                        claims.append(ctext)
        for exp in profile.get("experience", []):
            if isinstance(exp, dict) and str(exp.get("company", "")).strip().lower() == target:
                for cl in exp.get("claims", []):
                    ctext = str(cl.get("text", "")).strip() if isinstance(cl, dict) else ""
                    if ctext and ctext not in seen:
                        seen.add(ctext)
                        claims.append(ctext)

    return claims


def _dispute_public_payload(d: DisputeRecord) -> dict:
    return {
        "id": d.id,
        "candidate_id": d.candidate_id,
        "project_name": d.project_name,
        "category": d.category,
        "explanation": d.explanation,
        "links": d.links or [],
        "claimed_emails": d.claimed_emails or [],
        "claimed_email_source": "candidate-confirmed" if d.claimed_emails else None,
        "status": d.status,
        "label": "self-reported, not verified by public code",
        "verified": False,
        "followup_question": d.followup_question,
        "followup_answer": d.followup_answer,
        "followup_score": d.followup_score,
        "followup_feedback": d.followup_feedback,
        "regeneration_count": d.regeneration_count or 0,
        "max_regenerations": settings.max_dispute_regenerations,
        "question_history": d.question_history or [],
        "prompt_version": d.prompt_version,
        "created_at": d.created_at.isoformat(),
    }


@router.post("", status_code=201)
def create_candidate(
    payload: CandidateCreate,
    candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    now = utcnow()
    version = payload.notice_version or settings.notice_version

    candidate.processing_notice_accepted = payload.processing_notice_accepted
    if payload.processing_notice_accepted:
        candidate.processing_notice_accepted_at = now
        candidate.notice_version = version
    else:
        candidate.processing_notice_accepted_at = None

    candidate.data_consent = payload.data_consent
    if payload.data_consent:
        candidate.consent_at = now
        candidate.consent_withdrawn_at = None
        candidate.notice_version = version
    else:
        if candidate.consent_at is not None:
            candidate.consent_withdrawn_at = now

    if payload.notice_version and candidate.notice_version is None:
        candidate.notice_version = payload.notice_version

    db.commit()
    db.refresh(candidate)
    return candidate_public_payload(candidate)


@router.patch("/{candidate_id}/consent")
def update_consent(
    candidate_id: str,
    payload: ConsentUpdate,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    now = utcnow()
    version = payload.notice_version or candidate.notice_version or settings.notice_version

    candidate.data_consent = payload.data_consent
    if payload.data_consent:
        candidate.consent_at = now
        candidate.consent_withdrawn_at = None
        candidate.notice_version = version
    else:
        candidate.consent_withdrawn_at = now

    if payload.processing_notice_accepted is not None:
        candidate.processing_notice_accepted = payload.processing_notice_accepted
        if payload.processing_notice_accepted:
            if candidate.processing_notice_accepted_at is None:
                candidate.processing_notice_accepted_at = now
            candidate.notice_version = version
        else:
            candidate.processing_notice_accepted_at = None

    db.commit()
    db.refresh(candidate)
    return {
        "candidate_id": candidate.id,
        "processing_notice_accepted": candidate.processing_notice_accepted,
        "processing_notice_accepted_at": (
            candidate.processing_notice_accepted_at.isoformat()
            if candidate.processing_notice_accepted_at
            else None
        ),
        "notice_version": candidate.notice_version,
        "data_consent": candidate.data_consent,
        "consent_at": candidate.consent_at.isoformat() if candidate.consent_at else None,
        "consent_withdrawn_at": (
            candidate.consent_withdrawn_at.isoformat()
            if candidate.consent_withdrawn_at
            else None
        ),
    }


@router.post("/{candidate_id}/analyze", status_code=202)
async def analyze_candidate(
    candidate_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile | None = File(None),
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    if not candidate.processing_notice_accepted:
        raise HTTPException(
            status_code=403,
            detail="Processing notice must be accepted (processing_notice_accepted=true) before analysis.",
        )

    if candidate.analysis_status in ("queued", "running"):
        raise HTTPException(
            status_code=409,
            detail=f"Analysis already {candidate.analysis_status} for candidate {candidate_id}.",
        )

    clean_username = candidate.github_username.strip().lstrip("@")
    if not clean_username or not GITHUB_USERNAME_PATTERN.match(clean_username):
        raise HTTPException(status_code=400, detail="Invalid authenticated GitHub username.")

    cdir = pipeline_svc.candidate_cache_dir(candidate.id)
    cdir.mkdir(parents=True, exist_ok=True)
    pdf_bytes: bytes | None = None

    if file is not None and getattr(file, "filename", None):
        filename = (file.filename or "").lower()
        if filename and not filename.endswith(".pdf"):
            raise HTTPException(status_code=400, detail="Only PDF files are accepted.")

        max_bytes = settings.max_resume_pdf_bytes
        pdf_bytes = await file.read(max_bytes + 1)
        if not pdf_bytes:
            raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
        if len(pdf_bytes) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Resume PDF exceeds maximum size of {max_bytes // (1024 * 1024)}MB.",
            )
        if not pdf_bytes.startswith(b"%PDF-"):
            raise HTTPException(status_code=400, detail="Uploaded file is not a valid PDF.")

        # Validate PDF structure before extracting text
        try:
            from pypdf import PdfReader
            from io import BytesIO
            reader = PdfReader(BytesIO(pdf_bytes))
            if reader.is_encrypted:
                raise HTTPException(status_code=400, detail="Encrypted PDF files are not accepted.")
            page_count = len(reader.pages)
            if page_count > 10:
                raise HTTPException(status_code=400, detail=f"PDF contains {page_count} pages, exceeding the limit of 10.")
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"PDF validation failed: {e}")

        # Extract resume text after validation
        try:
            raw_text = pipeline_svc._extract_from_bytes(pdf_bytes)
            is_valid_resume, resume_err = pipeline_svc.validate_is_resume_text(raw_text)
            if not is_valid_resume:
                pipeline_svc._clear_prior_analysis_rows(db, candidate.id)
                candidate.analysis_status = "not_started"
                candidate.failing_stage = "extract"
                candidate.analysis_error = resume_err
                candidate.analysis_updated_at = utcnow()
                db.commit()
                raise HTTPException(
                    status_code=400,
                    detail=f"Document Rejected: {resume_err}",
                )
            (cdir / "resume.pdf").write_bytes(pdf_bytes)
            (cdir / "raw_text.txt").write_text(raw_text, encoding="utf-8")
        except HTTPException:
            raise
        except Exception as e:
            pipeline_svc._clear_prior_analysis_rows(db, candidate.id)
            candidate.analysis_status = "not_started"
            candidate.failing_stage = "extract"
            candidate.analysis_error = str(e)
            candidate.analysis_updated_at = utcnow()
            db.commit()
            raise HTTPException(
                status_code=400,
                detail=f"Could not extract text from uploaded PDF: {e}",
            )
    else:
        # Re-use existing cached resume
        has_cached = (
            (cdir / "raw_text.txt").exists()
            or (cdir / "resume.pdf").exists()
            or (cdir / "resume.json").exists()
        )
        existing_profile = (
            db.query(ResumeProfileRecord)
            .filter(ResumeProfileRecord.candidate_id == candidate.id)
            .first()
        )
        if not has_cached and not existing_profile:
            raise HTTPException(status_code=400, detail="Please upload a resume PDF.")
        if (cdir / "resume.pdf").exists():
            try:
                pdf_bytes = (cdir / "resume.pdf").read_bytes()
            except Exception:
                pdf_bytes = None

    candidate.github_username = clean_username
    candidate.analysis_status = "queued"
    candidate.failing_stage = None
    candidate.analysis_error = None
    candidate.analysis_updated_at = utcnow()
    db.commit()

    background_tasks.add_task(run_analysis, candidate.id, pdf_bytes)
    return {
        "candidate_id": candidate.id,
        "status": "queued",
    }


@router.get("/{candidate_id}/analysis")
def get_analysis(
    candidate_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    report_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate_id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    gh_rec = (
        db.query(GitHubProfileRecord)
        .filter(GitHubProfileRecord.candidate_id == candidate_id)
        .order_by(GitHubProfileRecord.id.desc())
        .first()
    )
    email_attr = build_email_attribution_payload(candidate, gh_rec)
    repo_gate = bool(report_rec and report_rec.evidence_gate_passed)
    gate_via_dispute, accepted_disputes = compute_dispute_gate(db, candidate.id, repo_gate)
    interest_domains = list(candidate.interest_domains or [])
    project_domains_list = serialize_project_domain_records(db, candidate.id, gh_rec=gh_rec)
    project_domains_map = {p["project_name"]: list(p["domains"]) for p in project_domains_list}

    if report_rec is None:
        return {
            "candidate_id": candidate.id,
            "github_username": candidate.github_username,
            "verified_emails": email_attr["github_verified"],
            "confirmed_email_source": "github-verified",
            "candidate_confirmed_emails": email_attr["candidate_confirmed"],
            "candidate_confirmed_email_source": "candidate-confirmed",
            "interest_domains": interest_domains,
            "project_domains": project_domains_list,
            "tag_corrections_used": candidate.tag_correction_count or 0,
            "max_tag_corrections": settings.max_tag_corrections,
            "in_domain_summary": compute_in_domain_summary(None, project_domains_map, interest_domains),
            "confirmed_email_commits": email_attr["commits_by_repo"],
            "email_attribution": email_attr,
            "processing_notice_accepted": candidate.processing_notice_accepted,
            "processing_notice_accepted_at": (
                candidate.processing_notice_accepted_at.isoformat()
                if candidate.processing_notice_accepted_at
                else None
            ),
            "notice_version": candidate.notice_version,
            "data_consent": candidate.data_consent,
            "consent_at": candidate.consent_at.isoformat() if candidate.consent_at else None,
            "status": candidate.analysis_status or "not_started",
            "failing_stage": candidate.failing_stage,
            "error": candidate.analysis_error,
            "evidence_gate_passed": None,
            "gate_via_dispute": gate_via_dispute,
            "accepted_disputes": len(accepted_disputes),
            "evidence_report": None,
            "rejection_feedback": [],
            "all_gaps": [],
        }

    report = EvidenceReport.model_validate(report_rec.report_data)
    report_payload = report.model_dump()
    report_payload.pop("model", None)
    for item in report_payload.get("results", []):
        if isinstance(item, dict):
            item.pop("model", None)
    prioritized_feedback, all_gaps = build_rejection_feedback(report)
    llm_calls_summary = None
    summary_path = candidate_cache_dir(candidate.id) / "upload_summary.json"
    if summary_path.exists():
        try:
            raw_summary = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(raw_summary, dict):
                llm_calls_summary = raw_summary
        except (OSError, json.JSONDecodeError, ValueError):
            llm_calls_summary = None

    return {
        "candidate_id": candidate.id,
        "github_username": candidate.github_username,
        "verified_emails": email_attr["github_verified"],
        "confirmed_email_source": "github-verified",
        "candidate_confirmed_emails": email_attr["candidate_confirmed"],
        "candidate_confirmed_email_source": "candidate-confirmed",
        "interest_domains": interest_domains,
        "project_domains": project_domains_list,
        "tag_corrections_used": candidate.tag_correction_count or 0,
        "max_tag_corrections": settings.max_tag_corrections,
        "in_domain_summary": compute_in_domain_summary(report, project_domains_map, interest_domains),
        "confirmed_email_commits": email_attr["commits_by_repo"],
        "email_attribution": email_attr,
        "processing_notice_accepted": candidate.processing_notice_accepted,
        "processing_notice_accepted_at": (
            candidate.processing_notice_accepted_at.isoformat()
            if candidate.processing_notice_accepted_at
            else None
        ),
        "notice_version": candidate.notice_version,
        "data_consent": candidate.data_consent,
        "consent_at": candidate.consent_at.isoformat() if candidate.consent_at else None,
        "status": candidate.analysis_status or "done",
        "failing_stage": candidate.failing_stage,
        "error": candidate.analysis_error,
        "evidence_gate_passed": report_rec.evidence_gate_passed,
        "gate_via_dispute": gate_via_dispute,
        "accepted_disputes": len(accepted_disputes),
        "evidence_report": report_payload,
        "rejection_feedback": prioritized_feedback,
        "all_gaps": all_gaps,
        "llm_calls_summary": llm_calls_summary,
        "prompt_version": report_rec.prompt_version,
        "created_at": report_rec.created_at.isoformat(),
    }


def _build_interests_payload(db: Session, candidate: Candidate) -> dict:
    dom_map = get_domain_map()
    selectable = get_selectable_domain_slugs()
    selected = [s for s in (candidate.interest_domains or []) if s in selectable]
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    report = EvidenceReport.model_validate(rep_rec.report_data) if rep_rec else None
    proj_domains = load_candidate_project_domains(db, candidate.id)
    return {
        "candidate_id": candidate.id,
        "interest_domains": selected,
        "interests": [dom_map[s] for s in selected if s in dom_map],
        "available_domains": list(get_selectable_domains()),
        "in_domain_summary": compute_in_domain_summary(report, proj_domains, selected),
    }


@router.get("/{candidate_id}/interests")
def get_candidate_interests(
    candidate_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    return _build_interests_payload(db, candidate)


@router.put("/{candidate_id}/interests")
def set_candidate_interests(
    candidate_id: str,
    payload: CandidateInterestsUpdate,
    skip_rescore: bool = Query(default=False),
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    candidate.interest_domains = list(payload.interest_domains)
    db.commit()
    db.refresh(candidate)
    if not skip_rescore and candidate.analysis_status not in ("queued", "running"):
        rescore_candidate_fit(db, candidate)
    return _build_interests_payload(db, candidate)


@router.patch("/{candidate_id}/projects/{name}/domains")
def update_project_domains(
    candidate_id: str,
    name: str,
    payload: ProjectDomainsUpdate,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    target_key = (name or "").strip().lower()
    if not target_key:
        raise HTTPException(status_code=404, detail="Project name is required")

    canon_name, matched_repo_name, repo_obj = resolve_candidate_project_repo(
        db,
        candidate.id,
        name,
    )
    if canon_name is None:
        raise HTTPException(status_code=404, detail=f"Project '{name}' not found for candidate")

    used_corrections = candidate.tag_correction_count or 0
    if used_corrections >= settings.max_tag_corrections:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Tag correction limit reached: maximum {settings.max_tag_corrections} "
                f"tag corrections allowed per candidate."
            ),
        )

    raw_tags = payload.normalized_tags()
    if not raw_tags:
        raise HTTPException(
            status_code=400,
            detail="Tag correction rejected: provide 1 or 2 domain tags, each with valid repository evidence.",
        )
    if len(raw_tags) > 2:
        raise HTTPException(
            status_code=400,
            detail="Tag correction rejected: at most 2 domain tags are allowed per project.",
        )

    valid_slugs = get_selectable_domain_slugs()
    seen_slugs: set[str] = set()
    cleaned_pairs: list[tuple[str, list]] = []
    for entry in raw_tags:
        slug = (entry.domain or "").strip()
        if not slug or slug not in valid_slugs:
            raise HTTPException(
                status_code=400,
                detail=f"Tag correction rejected: unknown domain slug '{entry.domain}'.",
            )
        if slug in seen_slugs:
            raise HTTPException(
                status_code=400,
                detail=f"Tag correction rejected: duplicate domain slug '{slug}'.",
            )
        seen_slugs.add(slug)
        cleaned_pairs.append((slug, list(entry.evidence or [])))

    if not repo_has_domain_facts(repo_obj):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Tag correction rejected: no verified repository facts available for "
                f"'{canon_name}' to validate cited evidence."
            ),
        )
    assert repo_obj is not None

    validated_tags: list[dict] = []
    validated_domains: list[str] = []
    unverified_reasons: list[str] = []
    has_verified_tag = False

    for slug, ev_items in cleaned_pairs:
        if not ev_items:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Tag correction rejected for '{slug}': each corrected tag must include "
                    f"at least one evidence item (language, dependency, topic, file, or README line)."
                ),
            )
        checked_ev: list[dict] = []
        seen_ev: set[tuple[str, str]] = set()
        for raw_ev in ev_items:
            verified_ev = validate_domain_evidence_item(raw_ev, repo_obj)
            if verified_ev is None:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Tag correction rejected for '{slug}': cited {raw_ev.kind} evidence "
                        f"'{raw_ev.detail}' was not found in '{canon_name}' repository facts."
                    ),
                )
            ev_key = (verified_ev.kind, verified_ev.detail)
            if ev_key not in seen_ev:
                seen_ev.add(ev_key)
                checked_ev.append(verified_ev.model_dump())

        if not checked_ev:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Tag correction rejected for '{slug}': no valid repository evidence matched "
                    f"'{canon_name}'."
                ),
            )

        matched_inds = find_matching_domain_indicators(checked_ev, slug)
        tag_verified = bool(matched_inds)
        if tag_verified:
            has_verified_tag = True
            tag_source = "candidate-corrected"
        else:
            tag_source = "candidate-corrected, unverified"
            ind_cfg = get_domain_indicators(slug)
            examples = [
                *ind_cfg.get("dependencies", [])[:5],
                *ind_cfg.get("languages", [])[:2],
            ]
            ex_text = f" (expected indicators e.g. {', '.join(examples)})" if examples else ""
            unverified_reasons.append(
                f"Cited evidence for '{slug}' does not match any indicator for domain '{slug}'{ex_text}; "
                "weight stays capped at the 'other' tier (0.3)."
            )

        validated_domains.append(slug)
        validated_tags.append(
            {
                "domain": slug,
                "evidence": checked_ev,
                "source": tag_source,
                "label": tag_source,
                "verified": tag_verified,
                "matched_indicators": matched_inds,
            }
        )

    row_source = (
        "candidate-corrected"
        if has_verified_tag and len(unverified_reasons) == 0
        else (
            "candidate-corrected"
            if has_verified_tag
            else "candidate-corrected, unverified"
        )
    )

    rows = (
        db.query(ProjectDomainTagRecord)
        .filter(ProjectDomainTagRecord.candidate_id == candidate.id)
        .order_by(ProjectDomainTagRecord.id.asc())
        .all()
    )
    rec = next((r for r in rows if r.project_name.strip().lower() == target_key), None)

    if rec is None:
        rec = ProjectDomainTagRecord(
            candidate_id=candidate.id,
            project_name=canon_name,
            matched_repo=matched_repo_name,
            domains=validated_domains,
            tags=validated_tags,
            source=row_source,
            llm_domains=[],
            model=settings.gemini_model,
            prompt_version=DOMAIN_TAGGER_PROMPT_VERSION,
        )
        db.add(rec)
    else:
        rec.domains = validated_domains
        rec.tags = validated_tags
        rec.source = row_source
        rec.updated_at = utcnow()

    candidate.tag_correction_count = used_corrections + 1
    db.commit()
    db.refresh(rec)
    db.refresh(candidate)

    if candidate.analysis_status not in ("queued", "running"):
        rescore_candidate_fit(db, candidate)

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    report = EvidenceReport.model_validate(rep_rec.report_data) if rep_rec else None
    proj_domains = load_candidate_project_domains(db, candidate.id)
    verified_overall = row_source == "candidate-corrected"
    resp_message = (
        " ".join(unverified_reasons)
        if unverified_reasons
        else "Tag correction verified against domain indicators and applied at full weight."
    )

    return {
        "candidate_id": candidate.id,
        "project_name": rec.project_name,
        "matched_repo": rec.matched_repo,
        "domains": list(rec.domains or []),
        "tags": list(rec.tags or []),
        "source": row_source,
        "label": row_source,
        "verified": verified_overall,
        "message": resp_message,
        "llm_domains": list(rec.llm_domains or []),
        "model": rec.model,
        "prompt_version": rec.prompt_version,
        "tag_corrections_used": candidate.tag_correction_count,
        "max_tag_corrections": settings.max_tag_corrections,
        "available_evidence": repo_evidence_options(repo_obj),
        "updated_at": rec.updated_at.isoformat() if rec.updated_at else None,
        "in_domain_summary": compute_in_domain_summary(
            report,
            proj_domains,
            list(candidate.interest_domains or []),
        ),
    }


@router.post("/{candidate_id}/disputes", status_code=201)
def create_dispute(
    candidate_id: str,
    payload: DisputeCreate,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    existing_count = (
        db.query(DisputeRecord)
        .filter(DisputeRecord.candidate_id == candidate.id)
        .count()
    )
    if existing_count >= settings.max_disputes_per_candidate:
        raise HTTPException(
            status_code=429,
            detail=f"Dispute limit reached: maximum {settings.max_disputes_per_candidate} disputes per candidate.",
        )

    if payload.category == "DIFFERENT_ACCOUNT" and payload.claimed_emails:
        merged = sorted(
            {
                e.strip().lower()
                for e in [*(candidate.candidate_confirmed_emails or []), *payload.claimed_emails]
                if isinstance(e, str) and e.strip()
            }
        )
        candidate.candidate_confirmed_emails = merged
        db.commit()
        try:
            rerun_github_attribution(db, candidate)
        except (httpx.HTTPError, ValueError) as err:
            db.rollback()
            logger.warning("GitHub attribution rerun failed for candidate=%s: %s", candidate.id, type(err).__name__)
            raise HTTPException(
                status_code=503,
                detail=_DISPUTE_RETRY_DETAIL,
                headers={"Retry-After": "15"},
            ) from err

    claim_texts = _collect_project_claims(db, candidate.id, payload.project_name)
    try:
        with scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"):
            followup_question = generate_dispute_question(
                project_name=payload.project_name,
                category=payload.category,
                claim_texts=claim_texts,
                explanation=payload.explanation,
            )
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        logger.warning("Dispute question generation failed: %s", type(err).__name__)
        raise HTTPException(
            status_code=503,
            detail=_DISPUTE_RETRY_DETAIL,
            headers={"Retry-After": "30"},
        ) from err

    dispute = DisputeRecord(
        candidate_id=candidate.id,
        project_name=payload.project_name,
        category=payload.category,
        explanation=payload.explanation,
        links=payload.links,
        claimed_emails=payload.claimed_emails if payload.category == "DIFFERENT_ACCOUNT" else [],
        status="pending_followup",
        followup_question=followup_question,
        model=settings.gemini_model,
        prompt_version=DISPUTE_PROMPT_VERSION,
    )
    db.add(dispute)
    db.commit()
    db.refresh(dispute)
    return _dispute_public_payload(dispute)


@router.get("/{candidate_id}/disputes")
def list_disputes(
    candidate_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(DisputeRecord)
        .filter(DisputeRecord.candidate_id == candidate.id)
        .order_by(DisputeRecord.created_at.asc())
        .all()
    )
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, accepted = compute_dispute_gate(db, candidate.id, repo_gate)
    return {
        "candidate_id": candidate.id,
        "count": len(rows),
        "max_disputes": settings.max_disputes_per_candidate,
        "accepted_count": len(accepted),
        "min_accepted_disputes": settings.min_accepted_disputes,
        "dispute_min_score": settings.dispute_min_score,
        "evidence_gate_passed": repo_gate,
        "gate_via_dispute": gate_via_dispute,
        "disputes": [_dispute_public_payload(d) for d in rows],
    }


@router.post("/{candidate_id}/disputes/{dispute_id}/answer")
def answer_dispute(
    candidate_id: str,
    dispute_id: str,
    payload: DisputeAnswerSubmit,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    dispute = (
        db.query(DisputeRecord)
        .filter(
            DisputeRecord.id == dispute_id,
            DisputeRecord.candidate_id == candidate.id,
        )
        .first()
    )
    if dispute is None:
        raise HTTPException(status_code=404, detail=f"Dispute {dispute_id} not found")
    if dispute.followup_answer is not None:
        regen_used = dispute.regeneration_count or 0
        if regen_used >= settings.max_dispute_regenerations:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"Dispute answer attempt limit reached: one answer attempt per question "
                    f"and maximum {settings.max_dispute_regenerations} question regenerations per dispute."
                ),
            )
        raise HTTPException(
            status_code=429,
            detail="Only one answer attempt is allowed per dispute follow-up question. Generate a new follow-up question to retry.",
        )
    if not dispute.followup_question:
        raise HTTPException(status_code=400, detail="Dispute has no follow-up question.")

    err_msg = _validate_answer_length(payload.answer)
    if err_msg is not None:
        raise HTTPException(status_code=400, detail=err_msg)

    claim_texts = _collect_project_claims(db, candidate.id, dispute.project_name)
    try:
        with scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"):
            scored, accepted = score_dispute_answer(
                dispute_id=dispute.id,
                project_name=dispute.project_name,
                category=dispute.category,
                claim_texts=claim_texts,
                explanation=dispute.explanation,
                question_text=dispute.followup_question,
                answer_text=payload.answer,
            )
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        logger.warning("Dispute follow-up scoring failed: %s", type(err).__name__)
        raise HTTPException(
            status_code=503,
            detail=_DISPUTE_RETRY_DETAIL,
            headers={"Retry-After": "30"},
        ) from err

    dispute.followup_answer = payload.answer
    dispute.followup_score = scored.score
    dispute.followup_feedback = scored.model_dump()
    dispute.status = "accepted" if accepted else "rejected"
    db.commit()
    db.refresh(dispute)

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)

    out = _dispute_public_payload(dispute)
    out["required_score"] = settings.dispute_min_score
    out["evidence_gate_passed"] = repo_gate
    out["gate_via_dispute"] = gate_via_dispute
    return out


@router.post("/{candidate_id}/disputes/{dispute_id}/regenerate")
def regenerate_dispute_followup(
    candidate_id: str,
    dispute_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    dispute = (
        db.query(DisputeRecord)
        .filter(
            DisputeRecord.id == dispute_id,
            DisputeRecord.candidate_id == candidate.id,
        )
        .first()
    )
    if dispute is None:
        raise HTTPException(status_code=404, detail=f"Dispute {dispute_id} not found")
    if dispute.status == "accepted":
        raise HTTPException(status_code=409, detail="Dispute has already passed; regeneration is not needed.")
    if dispute.followup_answer is None:
        raise HTTPException(
            status_code=409,
            detail="Submit an answer to the current follow-up question before requesting a new question.",
        )

    regen_used = dispute.regeneration_count or 0
    if regen_used >= settings.max_dispute_regenerations:
        raise HTTPException(
            status_code=429,
            detail=f"Dispute follow-up regeneration limit reached: maximum {settings.max_dispute_regenerations} regenerations per dispute.",
        )

    history = list(dispute.question_history or [])
    previous_questions = [
        str(entry.get("question", "")).strip()
        for entry in history
        if isinstance(entry, dict) and entry.get("question")
    ]
    if dispute.followup_question:
        previous_questions.append(dispute.followup_question)

    claim_texts = _collect_project_claims(db, candidate.id, dispute.project_name)
    try:
        with scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"), scoped_llm_cache_read(False):
            new_question = generate_dispute_question(
                project_name=dispute.project_name,
                category=dispute.category,
                claim_texts=claim_texts,
                explanation=dispute.explanation,
                previous_questions=previous_questions,
            )
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        logger.warning("Dispute question regeneration failed: %s", type(err).__name__)
        raise HTTPException(
            status_code=503,
            detail=_DISPUTE_RETRY_DETAIL,
            headers={"Retry-After": "30"},
        ) from err

    history.append(
        {
            "question": dispute.followup_question,
            "answer": dispute.followup_answer,
            "score": dispute.followup_score,
            "status": dispute.status,
        }
    )
    dispute.question_history = history
    dispute.regeneration_count = regen_used + 1
    dispute.followup_question = new_question
    dispute.followup_answer = None
    dispute.followup_score = None
    dispute.followup_feedback = None
    dispute.status = "pending_followup"
    db.commit()
    db.refresh(dispute)
    return _dispute_public_payload(dispute)


def _format_scored_startup_item(
    rank: int,
    rec: FitResultRecord,
    fit: FitResult,
    meta,
    dom_map: dict[str, dict],
    shortlist_meta: dict | None = None,
    facts: dict[str, Any] | None = None,
    eligibility: dict[str, Any] | None = None,
    unlock_rec: UnlockRecord | None = None,
) -> dict:
    """Serialize a fit-scored startup without exposing founder contact details."""
    dom_slug = meta.domain if meta else ""
    dom_info = dom_map.get(dom_slug)
    dom_label = (
        "Outside the supported domains"
        if dom_slug == "other"
        else (dom_info["name"] if dom_info else dom_slug)
    )
    sl = shortlist_meta or {}
    f = facts or {}
    return {
        "rank": rank,
        "startup_slug": rec.startup_slug,
        "name": meta.name if meta else rec.startup_slug,
        "domain": dom_slug,
        "domain_name": dom_label,
        "one_liner": meta.one_liner if meta else "",
        "tech_stack": list(meta.tech_stack) if meta else [],
        "started_in": f.get("started_in", "Undisclosed"),
        "founded_era": f.get("founded_era", "Unknown"),
        "funding_stage": f.get("funding_stage", "Undisclosed"),
        "investment": f.get("investment", "Undisclosed"),
        "growth": f.get("growth", "Active engineering team"),
        "headquarters": f.get("headquarters", "Remote / Global"),
        "website": f.get("website"),
        "has_founder_contact": bool(f.get("has_founder_contact")),
        "unlocked": unlock_rec is not None,
        "unlocked_at": unlock_rec.created_at.isoformat() if unlock_rec else None,
        "session_id": unlock_rec.session_id if unlock_rec else None,
        "eligibility": eligibility,
        "scored": True,
        "fit_status": "scored",
        "fit_status_label": "Scored",
        "shortlist_rank": sl.get("shortlist_rank"),
        "shortlist_score": sl.get("score"),
        "shortlist_reasons": list(sl.get("reasons") or []),
        "matched_dependencies": list(sl.get("matched_dependencies") or []),
        "matched_languages": list(sl.get("matched_languages") or []),
        "overall": fit.overall,
        "base_overall": fit.base_overall if fit.base_overall is not None else fit.overall,
        "interest_boost": fit.interest_boost,
        "ranking_score": fit.ranking_score if fit.ranking_score is not None else fit.overall,
        "interest_match": fit.interest_match,
        "interest_rank": fit.interest_rank,
        "ranking_reason": fit.ranking_reason,
        "domain_fit": fit.domain_fit,
        "skill_fit": fit.skill_fit,
        "weak_match": fit.weak_match,
        "gaps": list(fit.gaps or []),
        "matches": [m.model_dump() for m in fit.matches],
        "project_domain_weights": fit.project_domain_weights,
        "tech_overlap_sources": fit.tech_overlap_sources,
        "prompt_version": rec.prompt_version,
    }


@router.get("/{candidate_id}/startups")
def get_candidate_startups(
    candidate_id: str,
    q: str | None = Query(default=None),
    domain: str | None = Query(default=None),
    tech: str | None = Query(default=None),
    stage: str | None = Query(default=None),
    founded_era: str | None = Query(default=None),
    eligible_only: bool = Query(default=False),
    unlocked_only: bool = Query(default=False),
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    records = (
        db.query(FitResultRecord)
        .filter(FitResultRecord.candidate_id == candidate_id)
        .order_by(FitResultRecord.id.desc())
        .all()
    )
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )

    if candidate.analysis_status not in ("completed", "done"):
        if candidate.analysis_status in ("queued", "running"):
            raise HTTPException(status_code=409, detail="Analysis is still running.")
        if candidate.analysis_status == "failed":
            raise HTTPException(
                status_code=400,
                detail=candidate.analysis_error or "Resume analysis failed. Please upload a valid technical resume to view matched companies.",
            )
        raise HTTPException(status_code=404, detail="No verified resume found. Please upload a valid resume to view companies.")

    if not records or rep_rec is None:
        raise HTTPException(status_code=404, detail="No verified resume claims found. Please upload a valid resume to view companies.")

    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)
    gate_passed = bool(repo_gate or gate_via_dispute)
    if not gate_passed:
        return {
            "candidate_id": candidate.id,
            "status": candidate.analysis_status or "done",
            "gate_passed": False,
            "gate_result": "NEEDS ACTION / INSUFFICIENT EVIDENCE",
            "message": "Evidence Gate not passed. Your public code commits do not substantiate your resume claims. No companies unlocked.",
            "total_startups": 0,
            "scored_count": 0,
            "not_scored_count": 0,
            "eligible_count": 0,
            "unlocked_count": 0,
            "filter_options": {"domains": [], "tech_stacks": [], "stages": [], "founded_eras": []},
            "startups": [],
        }

    all_startups = pipeline_svc.load_all_startups()
    startup_meta = {sp.slug: sp for sp in all_startups}
    dom_map = get_domain_map()
    interest_domains = list(candidate.interest_domains or [])
    report = EvidenceReport.model_validate(rep_rec.report_data) if rep_rec else None

    unlock_rows = (
        db.query(UnlockRecord)
        .filter(UnlockRecord.candidate_id == candidate.id)
        .order_by(UnlockRecord.created_at.desc())
        .all()
    )
    unlock_by_slug: dict[str, UnlockRecord] = {}
    for u in unlock_rows:
        if u.startup_slug not in unlock_by_slug:
            unlock_by_slug[u.startup_slug] = u

    facts_by_slug = {
        sp.slug: get_startup_facts(sp, dom_map)
        for sp in all_startups
    }

    shortlist_all = shortlist_startups(
        interest_domains,
        report,
        all_startups,
        n=max(1, len(all_startups)),
    )
    shortlist_by_slug = {item["startup_slug"]: item for item in shortlist_all}

    latest_by_slug: dict[str, FitResultRecord] = {}
    for rec in records:
        if rec.startup_slug not in latest_by_slug:
            latest_by_slug[rec.startup_slug] = rec

    enriched: list[tuple[FitResultRecord, FitResult, object]] = []
    for rec in latest_by_slug.values():
        meta = startup_meta.get(rec.startup_slug)
        if meta is None:
            continue
        fit = FitResult.model_validate(rec.fit_data)
        if fit.ranking_score is None:
            fit = apply_startup_interest_ranking(fit, meta, interest_domains)
        enriched.append((rec, fit, meta))

    ordered = sorted(
        enriched,
        key=lambda row: (
            -(row[1].ranking_score if row[1].ranking_score is not None else row[1].overall),
            -row[1].overall,
            -row[1].domain_fit,
            -row[1].skill_fit,
            row[0].startup_slug,
        ),
    )

    project_domains_list = serialize_project_domain_records(db, candidate.id)
    project_domains_map = {p["project_name"]: list(p["domains"]) for p in project_domains_list}
    in_domain_summary = compute_in_domain_summary(report, project_domains_map, interest_domains)

    items = []
    scored_slugs: set[str] = set()
    for rank, (rec, fit, meta) in enumerate(ordered, start=1):
        scored_slugs.add(rec.startup_slug)
        sl_meta = shortlist_by_slug.get(rec.startup_slug)
        u_rec = unlock_by_slug.get(rec.startup_slug)
        elig = evaluate_knock_eligibility(
            report=report,
            repo_gate=repo_gate,
            gate_via_dispute=gate_via_dispute,
            fit=fit,
            shortlist_meta=sl_meta,
            already_unlocked=u_rec is not None,
        )
        items.append(
            _format_scored_startup_item(
                rank=rank,
                rec=rec,
                fit=fit,
                meta=meta,
                dom_map=dom_map,
                shortlist_meta=sl_meta,
                facts=facts_by_slug.get(rec.startup_slug),
                eligibility=elig,
                unlock_rec=u_rec,
            )
        )

    for sl in shortlist_all:
        slug = sl["startup_slug"]
        if slug in scored_slugs:
            continue
        meta = startup_meta.get(slug)
        if meta is None:
            continue
        dom_slug = meta.domain if meta else sl.get("domain", "")
        dom_info = dom_map.get(dom_slug)
        dom_label = (
            "Outside the supported domains"
            if dom_slug == "other"
            else (dom_info["name"] if dom_info else dom_slug)
        )
        f = facts_by_slug.get(slug, {})
        u_rec = unlock_by_slug.get(slug)
        elig = evaluate_knock_eligibility(
            report=report,
            repo_gate=repo_gate,
            gate_via_dispute=gate_via_dispute,
            fit=None,
            shortlist_meta=sl,
            already_unlocked=u_rec is not None,
        )
        items.append(
            {
                "rank": len(items) + 1,
                "startup_slug": slug,
                "name": meta.name if meta else sl.get("name", slug),
                "domain": dom_slug,
                "domain_name": dom_label,
                "one_liner": meta.one_liner if meta else "",
                "tech_stack": list(meta.tech_stack) if meta else [],
                "started_in": f.get("started_in", "Undisclosed"),
                "founded_era": f.get("founded_era", "Unknown"),
                "funding_stage": f.get("funding_stage", "Undisclosed"),
                "investment": f.get("investment", "Undisclosed"),
                "growth": f.get("growth", "Active engineering team"),
                "headquarters": f.get("headquarters", "Remote / Global"),
                "website": f.get("website"),
                "has_founder_contact": bool(f.get("has_founder_contact")),
                "unlocked": u_rec is not None,
                "unlocked_at": u_rec.created_at.isoformat() if u_rec else None,
                "session_id": u_rec.session_id if u_rec else None,
                "eligibility": elig,
                "scored": False,
                "fit_status": "not_scored_yet",
                "fit_status_label": "Not scored yet",
                "shortlist_rank": sl.get("shortlist_rank"),
                "shortlist_score": sl.get("score"),
                "shortlist_reasons": list(sl.get("reasons") or []),
                "matched_dependencies": list(sl.get("matched_dependencies") or []),
                "matched_languages": list(sl.get("matched_languages") or []),
                "overall": None,
                "base_overall": None,
                "interest_boost": 0.0,
                "ranking_score": None,
                "interest_match": bool(sl.get("in_interests")),
                "interest_rank": sl.get("interest_rank"),
                "ranking_reason": sl.get("reason"),
                "domain_fit": None,
                "skill_fit": None,
                "weak_match": None,
                "gaps": [],
                "matches": [],
                "project_domain_weights": {},
                "tech_overlap_sources": {},
                "prompt_version": None,
            }
        )

    # Build available filter options before applying query filters
    domains_seen: dict[str, str] = {}
    tech_set: set[str] = set()
    stage_set: set[str] = set()
    era_set: set[str] = set()
    for it in items:
        if it.get("domain"):
            domains_seen[it["domain"]] = it.get("domain_name") or it["domain"]
        for t in it.get("tech_stack") or []:
            tech_set.add(t)
        if it.get("funding_stage"):
            stage_set.add(it["funding_stage"])
        if it.get("founded_era") and it["founded_era"] != "Unknown":
            era_set.add(it["founded_era"])

    filtered = items
    if q and q.strip():
        needle = q.strip().lower()
        filtered = [
            it for it in filtered
            if needle in (it.get("name") or "").lower()
            or needle in (it.get("one_liner") or "").lower()
            or needle in (it.get("domain_name") or "").lower()
            or any(needle in t.lower() for t in (it.get("tech_stack") or []))
        ]
    if domain and domain.strip() and domain.strip().lower() != "all":
        d_target = domain.strip().lower()
        filtered = [it for it in filtered if (it.get("domain") or "").lower() == d_target]
    if tech and tech.strip() and tech.strip().lower() != "all":
        t_target = tech.strip().lower()
        filtered = [
            it for it in filtered
            if any(t.lower() == t_target for t in (it.get("tech_stack") or []))
        ]
    if stage and stage.strip() and stage.strip().lower() != "all":
        s_target = stage.strip().lower()
        filtered = [it for it in filtered if (it.get("funding_stage") or "").lower() == s_target]
    if founded_era and founded_era.strip() and founded_era.strip().lower() != "all":
        e_target = founded_era.strip().lower()
        filtered = [it for it in filtered if (it.get("founded_era") or "").lower() == e_target]
    if eligible_only:
        filtered = [it for it in filtered if bool((it.get("eligibility") or {}).get("eligible"))]
    if unlocked_only:
        filtered = [it for it in filtered if bool(it.get("unlocked"))]

    scored_count = len(scored_slugs)
    total_startups = len(filtered)
    eligible_count = sum(1 for it in items if bool((it.get("eligibility") or {}).get("eligible")))
    unlocked_count = sum(1 for it in items if bool(it.get("unlocked")))
    return {
        "candidate_id": candidate.id,
        "status": candidate.analysis_status or "done",
        "interest_domains": interest_domains,
        "project_domains": project_domains_list,
        "in_domain_summary": in_domain_summary,
        "shortlist_limit": settings.fit_shortlist_limit,
        "total_startups": total_startups,
        "all_startups_count": len(items),
        "scored_count": scored_count,
        "not_scored_count": max(0, len(items) - scored_count),
        "eligible_count": eligible_count,
        "unlocked_count": unlocked_count,
        "filter_options": {
            "domains": [{"slug": k, "name": v} for k, v in sorted(domains_seen.items(), key=lambda kv: kv[1])],
            "tech_stacks": sorted(tech_set),
            "stages": sorted(stage_set),
            "founded_eras": sorted(era_set),
        },
        "startups": filtered,
    }


def _gather_company_details(startup, dom_map: dict[str, dict]) -> dict[str, Any]:
    return get_startup_facts(startup, dom_map)


def _serialize_knock_outreach(draft: OutreachDraftRecord | None) -> dict | None:
    if draft is None:
        return None
    return {
        "id": draft.id,
        "session_id": draft.session_id,
        "candidate_id": draft.candidate_id,
        "startup_slug": draft.startup_slug,
        "subject": draft.subject,
        "draft_text": draft.draft_text,
        "copy_ready_text": build_copy_ready_text(draft.subject, draft.draft_text),
        "mailto_link": build_mailto_link(draft.subject, draft.draft_text),
        "word_count": count_words(draft.draft_text),
        "max_words": settings.outreach_max_words,
        "cited_facts": list(draft.cited_facts or []),
        "hard_problem_id": draft.hard_problem_id,
        "model": draft.model,
        "prompt_version": draft.prompt_version,
        "updated_at": draft.updated_at.isoformat() if draft.updated_at else draft.created_at.isoformat(),
    }


def _collect_unlock_extras(
    db: Session,
    candidate: Candidate,
    startup,
    rep_rec: EvidenceReportRecord | None,
    fit_rec: FitResultRecord | None,
    unlock_rec: UnlockRecord,
    gate_via_dispute: bool,
) -> dict[str, Any]:
    gh_rec = (
        db.query(GitHubProfileRecord)
        .filter(GitHubProfileRecord.candidate_id == candidate.id)
        .order_by(GitHubProfileRecord.id.desc())
        .first()
    )
    report = EvidenceReport.model_validate(rep_rec.report_data) if rep_rec else None
    disclosure = pipeline_svc.build_founder_disclosure(db, candidate, report, gh_rec, fit_rec=fit_rec)

    draft_rec = None
    if unlock_rec.session_id:
        draft_rec = (
            db.query(OutreachDraftRecord)
            .filter(
                OutreachDraftRecord.candidate_id == candidate.id,
                OutreachDraftRecord.session_id == unlock_rec.session_id,
            )
            .order_by(OutreachDraftRecord.updated_at.desc())
            .first()
        )
    if draft_rec is None:
        draft_rec = (
            db.query(OutreachDraftRecord)
            .filter(
                OutreachDraftRecord.candidate_id == candidate.id,
                OutreachDraftRecord.startup_slug == startup.slug,
            )
            .order_by(OutreachDraftRecord.updated_at.desc())
            .first()
        )

    card_rec = (
        db.query(ProofCardRecord)
        .filter(
            ProofCardRecord.candidate_id == candidate.id,
            ProofCardRecord.startup_slug == startup.slug,
            ProofCardRecord.revoked_at.is_(None),
        )
        .order_by(ProofCardRecord.created_at.desc())
        .first()
    )

    outreach_payload = _serialize_knock_outreach(draft_rec)
    card_payload = serialize_proof_card_meta(card_rec) if card_rec else None
    gate_path = "dispute" if gate_via_dispute else "evidence"
    founder_preview = build_founder_inbox_preview(
        candidate_handle=candidate.github_username,
        startup=startup,
        disclosure=disclosure,
        report=report,
        subject=outreach_payload["subject"] if outreach_payload else f"{startup.name}: verified engineering proof",
        draft_text=outreach_payload["draft_text"] if outreach_payload else "",
        proof_card_url=card_payload["public_url"] if card_payload else None,
        gate_path=gate_path,
    )

    return {
        "unlocked": True,
        "candidate_id": candidate.id,
        "session_id": unlock_rec.session_id,
        "startup_slug": startup.slug,
        "gate_path": gate_path,
        "founder": startup.founder.model_dump() if startup.founder else None,
        "verified_projects": disclosure["verified_projects"],
        "disputed_projects": disclosure["disputed_projects"],
        "email_attribution": disclosure["email_attribution"],
        "project_domain_tags": disclosure["project_domain_tags"],
        "domain_weights": disclosure["domain_weights"],
        "outreach_draft": outreach_payload,
        "proof_card": card_payload,
        "founder_inbox_preview": founder_preview,
        "unlocked_at": unlock_rec.created_at.isoformat(),
    }


def _get_or_score_startup_detail(
    candidate: Candidate,
    startup_slug: str,
    db: Session,
) -> dict:
    startup = pipeline_svc.load_startup_profile(startup_slug)
    if startup is None:
        raise HTTPException(status_code=404, detail=f"Startup '{startup_slug}' not found")

    if candidate.analysis_status in ("queued", "running"):
        raise HTTPException(status_code=409, detail="Analysis is still running.")

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec is None:
        if candidate.analysis_status == "failed":
            raise HTTPException(
                status_code=503 if "unavailable" in (candidate.analysis_error or "").lower() else 400,
                detail=candidate.analysis_error or f"Analysis failed at stage '{candidate.failing_stage}'. Please retry.",
            )
        raise HTTPException(status_code=400, detail="Run analysis before scoring a startup.")

    try:
        rec, fit, cache_hit = pipeline_svc.score_startup_on_demand(db, candidate, startup)
    except pipeline_svc.OnDemandFitQuotaError as err:
        raise HTTPException(status_code=429, detail=str(err)) from err
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    except (genai_errors.APIError, httpx.HTTPError) as err:
        logger.warning("On-demand fit scoring failed for %s/%s: %s", candidate.id, startup_slug, type(err).__name__)
        raise HTTPException(
            status_code=503,
            detail="Upstream fit scoring service is temporarily unavailable. Please retry in a few moments.",
            headers={"Retry-After": "30"},
        ) from err

    interest_domains = list(candidate.interest_domains or [])
    if fit.ranking_score is None:
        fit = apply_startup_interest_ranking(fit, startup, interest_domains)
    report = EvidenceReport.model_validate(rep_rec.report_data)
    sl_entries = shortlist_startups(interest_domains, report, [startup], n=1)
    sl_meta = sl_entries[0] if sl_entries else None
    dom_map = get_domain_map()
    company_details = _gather_company_details(startup, dom_map)

    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)
    unlock_rec = (
        db.query(UnlockRecord)
        .filter(
            UnlockRecord.candidate_id == candidate.id,
            UnlockRecord.startup_slug == startup.slug,
        )
        .order_by(UnlockRecord.created_at.desc())
        .first()
    )
    eligibility = evaluate_knock_eligibility(
        report=report,
        repo_gate=repo_gate,
        gate_via_dispute=gate_via_dispute,
        fit=fit,
        shortlist_meta=sl_meta,
        already_unlocked=unlock_rec is not None,
    )

    payload = _format_scored_startup_item(
        rank=1,
        rec=rec,
        fit=fit,
        meta=startup,
        dom_map=dom_map,
        shortlist_meta=sl_meta,
        facts=company_details,
        eligibility=eligibility,
        unlock_rec=unlock_rec,
    )
    unlocked_info = (
        _collect_unlock_extras(db, candidate, startup, rep_rec, rec, unlock_rec, gate_via_dispute)
        if unlock_rec is not None
        else None
    )
    payload.update(
        {
            "candidate_id": candidate.id,
            "cache_hit": cache_hit,
            "hard_problems": company_details["hard_problems"],
            "founder": company_details.get("founder"),
            "website": company_details.get("website"),
            "company_details": company_details,
            "unlocked_info": unlocked_info,
        }
    )
    return payload


class DirectKnockRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    custom_note: str | None = None


@router.post("/{candidate_id}/startups/{startup_slug}/knock")
def direct_knock_startup(
    candidate_id: str,
    startup_slug: str,
    payload: DirectKnockRequest | None = None,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    """Filter-gated direct Knock unlock: zero timed test, zero weekly cap."""
    startup = pipeline_svc.load_startup_profile(startup_slug)
    if startup is None:
        raise HTTPException(status_code=404, detail=f"Startup '{startup_slug}' not found")

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec is None:
        raise HTTPException(status_code=400, detail="Complete GitHub & resume verification first.")

    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)
    report = EvidenceReport.model_validate(rep_rec.report_data)

    try:
        fit_rec, fit, _ = pipeline_svc.score_startup_on_demand(db, candidate, startup)
    except pipeline_svc.OnDemandFitQuotaError as err:
        raise HTTPException(status_code=429, detail=str(err)) from err
    except (genai_errors.APIError, httpx.HTTPError) as err:
        raise HTTPException(
            status_code=503,
            detail="Upstream fit scoring service is temporarily unavailable. Please retry in a few moments.",
            headers={"Retry-After": "30"},
        ) from err

    interest_domains = list(candidate.interest_domains or [])
    sl_entries = shortlist_startups(interest_domains, report, [startup], n=1)
    sl_meta = sl_entries[0] if sl_entries else None

    existing_unlock = (
        db.query(UnlockRecord)
        .filter(
            UnlockRecord.candidate_id == candidate.id,
            UnlockRecord.startup_slug == startup.slug,
        )
        .order_by(UnlockRecord.created_at.desc())
        .first()
    )
    eligibility = evaluate_knock_eligibility(
        report=report,
        repo_gate=repo_gate,
        gate_via_dispute=gate_via_dispute,
        fit=fit,
        shortlist_meta=sl_meta,
        already_unlocked=existing_unlock is not None,
    )

    if not eligibility["eligible"] and existing_unlock is None:
        raise HTTPException(
            status_code=403,
            detail=eligibility["blocked_reason"] or "Eligibility filters not met for this startup.",
        )

    if existing_unlock is not None:
        # Backfill session_id if missing so outreach/proof-cards work cleanly
        if not existing_unlock.session_id:
            sess = TestSessionRecord(
                candidate_id=candidate.id,
                startup_slug=startup.slug,
                weak_match=False,
                closest_verified_work=[],
                questions=[],
                answers={},
                followups={},
                followup_answers={},
                scores=[],
                total=None,
                passed=True,
                used_dispute=bool(gate_via_dispute),
                seconds_per_question={},
                question_started_at={},
                model="evidence-filter",
                prompt_version="knock-filter-v1",
            )
            db.add(sess)
            db.flush()
            existing_unlock.session_id = sess.id
            db.commit()
            db.refresh(existing_unlock)
        out = _collect_unlock_extras(db, candidate, startup, rep_rec, fit_rec, existing_unlock, gate_via_dispute)
        out["eligibility"] = eligibility
        out["already_unlocked"] = True
        return out

    # Create evidence-verified session record (no quiz questions required)
    sess = TestSessionRecord(
        candidate_id=candidate.id,
        startup_slug=startup.slug,
        weak_match=False,
        closest_verified_work=[],
        questions=[],
        answers={},
        followups={},
        followup_answers={},
        scores=[],
        total=None,
        passed=True,
        used_dispute=bool(gate_via_dispute),
        seconds_per_question={},
        question_started_at={},
        model="evidence-filter",
        prompt_version="knock-filter-v1",
    )
    db.add(sess)
    db.flush()

    unlock = UnlockRecord(
        candidate_id=candidate.id,
        session_id=sess.id,
        startup_slug=startup.slug,
    )
    db.add(unlock)
    db.commit()
    db.refresh(unlock)

    # Generate grounded outreach draft (falls back to deterministic template if LLM unavailable)
    custom_note = (payload.custom_note if payload else None) or None
    disputes = (
        db.query(DisputeRecord)
        .filter(DisputeRecord.candidate_id == candidate.id)
        .order_by(DisputeRecord.created_at.asc())
        .all()
    )
    disputed_names = [d.project_name for d in disputes]
    forbidden_terms: list[str] = [
        *(candidate.verified_emails or []),
        *(candidate.candidate_confirmed_emails or []),
    ]
    res_rec = (
        db.query(ResumeProfileRecord)
        .filter(ResumeProfileRecord.candidate_id == candidate.id)
        .order_by(ResumeProfileRecord.id.desc())
        .first()
    )
    if res_rec and isinstance(res_rec.parsed_profile, dict):
        try:
            resume = ResumeProfile.model_validate(res_rec.parsed_profile)
            forbidden_terms.extend([e.institution for e in resume.education if e.institution])
            forbidden_terms.extend([e.company for e in resume.experience if e.company])
        except ValueError:
            pass

    draft_result = None
    if not custom_note:
        try:
            with (
                scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"),
                scoped_llm_stage("outreach_draft"),
            ):
                draft_result = draft_outreach(
                    report=report,
                    startup=startup,
                    passed_answers=[],
                    disputed_project_names=disputed_names,
                    forbidden_personal_terms=forbidden_terms,
                    proof_card_url=None,
                )
        except Exception:
            draft_result = None

    if draft_result is None:
        try:
            draft_result = build_fallback_outreach_draft(
                report=report,
                startup=startup,
                disputed_project_names=disputed_names,
                forbidden_personal_terms=forbidden_terms,
                proof_card_url=None,
                custom_note=custom_note,
            )
        except Exception:
            draft_result = None

    if draft_result is not None:
        now = utcnow()
        draft_rec = OutreachDraftRecord(
            candidate_id=candidate.id,
            session_id=sess.id,
            startup_slug=startup.slug,
            subject=draft_result["subject"],
            draft_text=draft_result["draft_text"],
            cited_facts=draft_result["cited_facts"],
            hard_problem_id=draft_result.get("hard_problem_id"),
            model=draft_result["model"],
            prompt_version=draft_result["prompt_version"],
            created_at=now,
            updated_at=now,
        )
        db.add(draft_rec)
        db.commit()

    out = _collect_unlock_extras(db, candidate, startup, rep_rec, fit_rec, unlock, gate_via_dispute)
    out["eligibility"] = eligibility
    out["already_unlocked"] = False
    return out


@router.get("/{candidate_id}/unlocks")
def list_candidate_unlocks(
    candidate_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(UnlockRecord)
        .filter(UnlockRecord.candidate_id == candidate.id)
        .order_by(UnlockRecord.created_at.desc())
        .all()
    )
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)

    seen_slugs: set[str] = set()
    unlocks_out: list[dict] = []
    for u in rows:
        if u.startup_slug in seen_slugs:
            continue
        seen_slugs.add(u.startup_slug)
        startup = pipeline_svc.load_startup_profile(u.startup_slug)
        if startup is None:
            continue
        fit_rec = (
            db.query(FitResultRecord)
            .filter(
                FitResultRecord.candidate_id == candidate.id,
                FitResultRecord.startup_slug == startup.slug,
            )
            .order_by(FitResultRecord.id.desc())
            .first()
        )
        item = _collect_unlock_extras(db, candidate, startup, rep_rec, fit_rec, u, gate_via_dispute)
        item["startup_name"] = startup.name
        item["startup_domain"] = startup.domain
        item["startup_one_liner"] = startup.one_liner
        unlocks_out.append(item)
    return {"candidate_id": candidate.id, "unlocks": unlocks_out}


@router.get("/{candidate_id}/startups/{startup_slug}")
def get_candidate_startup_detail(
    candidate_id: str,
    startup_slug: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    return _get_or_score_startup_detail(candidate, startup_slug, db)


@router.post("/{candidate_id}/startups/{startup_slug}/score")
def score_candidate_startup_on_demand(
    candidate_id: str,
    startup_slug: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    return _get_or_score_startup_detail(candidate, startup_slug, db)


@router.post("/{candidate_id}/proof-cards")
def create_or_preview_proof_card(
    candidate_id: str,
    payload: ProofCardCreate,
    response: Response,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(TestSessionRecord)
        .filter(
            TestSessionRecord.id == payload.session_id,
            TestSessionRecord.candidate_id == candidate.id,
        )
        .first()
    )
    if sess is None:
        raise HTTPException(status_code=404, detail=f"Session {payload.session_id} not found")
    if sess.weak_match or not sess.passed:
        raise HTTPException(
            status_code=403,
            detail="A Proof Card can only be created for a completed and passed assessment session.",
        )

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec is None:
        raise HTTPException(status_code=400, detail="No evidence report found for candidate.")
    repo_gate = bool(rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)
    if not (repo_gate or gate_via_dispute):
        raise HTTPException(
            status_code=403,
            detail="Proof Card denied: neither the evidence gate nor the dispute gate has passed.",
        )

    startup = load_startup_profile(sess.startup_slug)
    if startup is None:
        raise HTTPException(status_code=404, detail=f"Startup '{sess.startup_slug}' not found")

    report = EvidenceReport.model_validate(rep_rec.report_data)
    snapshot = build_proof_card_snapshot(db, candidate, sess, report, startup)
    digest = compute_preview_digest(snapshot)

    if not payload.approve:
        sess.proof_preview_digest = digest
        db.commit()
        return {
            "preview": True,
            "created": False,
            "approve_required": True,
            "preview_digest": digest,
            "expires_in_days": settings.proof_card_ttl_days,
            "card": snapshot,
        }

    if not sess.proof_preview_digest:
        raise HTTPException(
            status_code=400,
            detail="Preview the proof card content first, then resubmit with approve=true to create it.",
        )
    if (payload.preview_digest and payload.preview_digest != sess.proof_preview_digest) or (
        digest != sess.proof_preview_digest
    ):
        raise HTTPException(
            status_code=409,
            detail="Proof card content changed since preview. Preview again before approving.",
        )

    now = utcnow()
    rec = ProofCardRecord(
        candidate_id=candidate.id,
        session_id=sess.id,
        startup_slug=startup.slug,
        token=generate_proof_token(),
        snapshot_data=snapshot,
        expires_at=compute_expiry_time(now),
        created_at=now,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    response.status_code = 201
    out = serialize_proof_card_meta(rec)
    out["preview"] = False
    out["created"] = True
    out["card"] = snapshot
    return out


@router.get("/{candidate_id}/proof-cards")
def list_proof_cards(
    candidate_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(ProofCardRecord)
        .filter(ProofCardRecord.candidate_id == candidate.id)
        .order_by(ProofCardRecord.created_at.desc())
        .all()
    )
    return {
        "candidate_id": candidate.id,
        "cards": [serialize_proof_card_meta(row) for row in rows],
    }


@router.post("/{candidate_id}/proof-cards/{card_id}/revoke")
def revoke_proof_card(
    candidate_id: str,
    card_id: str,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(ProofCardRecord)
        .filter(
            ProofCardRecord.id == card_id,
            ProofCardRecord.candidate_id == candidate.id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail="Proof card not found.")
    if rec.revoked_at is None:
        rec.revoked_at = utcnow()
        db.commit()
        db.refresh(rec)
    return serialize_proof_card_meta(rec)


@router.delete("/{candidate_id}")
def delete_candidate(
    candidate_id: str,
    response: Response,
    candidate: Candidate = Depends(require_owned_candidate),
    db: Session = Depends(get_db),
):
    if candidate.analysis_status in ("queued", "running"):
        raise HTTPException(
            status_code=409,
            detail="Cannot delete candidate while analysis is queued or running.",
        )

    try:
        db.query(ProofCardRecord).filter(ProofCardRecord.candidate_id == candidate_id).delete()
        db.query(OutreachDraftRecord).filter(OutreachDraftRecord.candidate_id == candidate_id).delete()
        db.query(UnlockRecord).filter(UnlockRecord.candidate_id == candidate_id).delete()
        db.query(DisputeRecord).filter(DisputeRecord.candidate_id == candidate_id).delete()
        db.query(TestSessionRecord).filter(TestSessionRecord.candidate_id == candidate_id).delete()
        db.query(FitResultRecord).filter(FitResultRecord.candidate_id == candidate_id).delete()
        db.query(ProjectDomainTagRecord).filter(ProjectDomainTagRecord.candidate_id == candidate_id).delete()
        db.query(EvidenceReportRecord).filter(EvidenceReportRecord.candidate_id == candidate_id).delete()
        db.query(GitHubProfileRecord).filter(GitHubProfileRecord.candidate_id == candidate_id).delete()
        db.query(ResumeProfileRecord).filter(ResumeProfileRecord.candidate_id == candidate_id).delete()
        db.delete(candidate)
        db.commit()
    except Exception as err:
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to delete candidate records.") from err

    try:
        delete_candidate_cache(candidate_id)
    except OSError as err:
        raise HTTPException(status_code=500, detail="Failed to delete candidate cached files.") from err

    clear_session_cookie(response)
    return {"deleted": True, "candidate_id": candidate_id}
