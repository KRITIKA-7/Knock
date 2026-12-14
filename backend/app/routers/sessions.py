from datetime import datetime, timedelta, timezone
import logging
import time
from fastapi import APIRouter, Depends, HTTPException
from google.genai import errors as genai_errors
import httpx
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
    ResumeProfileRecord,
    TestSessionRecord,
    UnlockRecord,
    utcnow,
)
from backend.app.schemas import (
    AnswerSubmit,
    EvidenceReport,
    FitResult,
    GitHubProfile,
    OutreachDraftRequest,
    OutreachDraftUpdate,
    Question,
    ResumeProfile,
    SessionCreate,
    TestSession,
)
from backend.app.services.answer_scorer import (
    PROMPT_VERSION as SCORER_PROMPT_VERSION,
    _validate_answer_length,
    evaluate_session,
    generate_followup,
)
from backend.app.services.auth import require_authenticated_candidate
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
    validate_outreach_draft,
)
from backend.app.services import pipeline as pipeline_svc
from backend.app.services.pipeline import (
    build_founder_disclosure,
    candidate_cache_dir,
    compute_dispute_gate,
    load_candidate_project_domains,
    load_startup_profile,
)
from backend.app.services.question_generator import (
    generate_questions,
    load_persisted_fit_and_qset,
    save_persisted_fit_and_qset,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/sessions", tags=["sessions"])

_RETRY_DETAIL = "Upstream assessment service is temporarily unavailable. Please retry in a few moments."


def _raise_upstream_503(context: str, err: Exception, candidate_id: str | None = None) -> None:
    logger.warning("%s failed due to %s", context, type(err).__name__)
    if candidate_id:
        with scoped_llm_cache_dir(candidate_cache_dir(candidate_id) / "llm"):
            record_telemetry_event({"kind": "http_503", "stage": context, "error": type(err).__name__})
    raise HTTPException(
        status_code=503,
        detail=_RETRY_DETAIL,
        headers={"Retry-After": "30"},
    ) from err


def _get_owned_session_or_404(
    db: Session,
    session_id: str,
    candidate_id: str,
) -> TestSessionRecord:
    rec = (
        db.query(TestSessionRecord)
        .filter(
            TestSessionRecord.id == session_id,
            TestSessionRecord.candidate_id == candidate_id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Session {session_id} not found")
    return rec


def _elapsed_seconds(started_at: dict, key: str) -> float:
    now = datetime.now(timezone.utc)
    raw_ts = started_at.get(key)
    if not isinstance(raw_ts, str):
        return 0.0
    try:
        dt = datetime.fromisoformat(raw_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return round(max(0.0, (now - dt).total_seconds()), 2)
    except ValueError:
        return 0.0


def _score_session_record(db: Session, rec: TestSessionRecord) -> tuple[TestSession, bool, bool]:
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == rec.candidate_id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, rec.candidate_id, repo_gate)
    if gate_via_dispute:
        rec.used_dispute = True

    questions = [Question.model_validate(q) for q in (rec.questions or [])]
    evaluated = evaluate_session(
        startup_slug=rec.startup_slug,
        questions=questions,
        answers=rec.answers or {},
        followup_answers=rec.followup_answers or {},
        followups=rec.followups or {},
        seconds_per_question=rec.seconds_per_question or {},
        used_dispute=rec.used_dispute,
    )
    rec.scores = [s.model_dump() for s in evaluated.scores]
    rec.total = evaluated.total
    rec.passed = evaluated.passed
    rec.model = evaluated.model
    rec.prompt_version = evaluated.prompt_version
    return evaluated, repo_gate, gate_via_dispute


@router.post("", status_code=201)
def create_session(
    payload: SessionCreate,
    candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    if payload.candidate_id is not None and payload.candidate_id != candidate.id:
        raise HTTPException(status_code=404, detail=f"Candidate {payload.candidate_id} not found")

    startup = pipeline_svc.load_startup_profile(payload.startup_slug)
    if startup is None:
        raise HTTPException(status_code=404, detail=f"Startup '{payload.startup_slug}' not found")

    if candidate.analysis_status in ("queued", "running"):
        raise HTTPException(status_code=409, detail="Candidate analysis is still running.")

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    fit_rec = (
        db.query(FitResultRecord)
        .filter(
            FitResultRecord.candidate_id == candidate.id,
            FitResultRecord.startup_slug == payload.startup_slug,
        )
        .order_by(FitResultRecord.id.desc())
        .first()
    )
    if fit_rec is None:
        if rep_rec is None:
            raise HTTPException(
                status_code=400,
                detail=f"No fit result for startup '{payload.startup_slug}'; run analysis first.",
            )
        try:
            fit_rec, _, _ = pipeline_svc.score_startup_on_demand(db, candidate, startup)
        except pipeline_svc.OnDemandFitQuotaError as err:
            raise HTTPException(status_code=429, detail=str(err)) from err
        except (genai_errors.APIError, httpx.HTTPError) as err:
            _raise_upstream_503("on_demand_fit", err, candidate.id)
    gh_rec = (
        db.query(GitHubProfileRecord)
        .filter(GitHubProfileRecord.candidate_id == candidate.id)
        .order_by(GitHubProfileRecord.id.desc())
        .first()
    )

    fit = FitResult.model_validate(fit_rec.fit_data)
    report = EvidenceReport.model_validate(rep_rec.report_data) if rep_rec else None
    github = GitHubProfile.model_validate(gh_rec.profile_data) if gh_rec else None

    has_prior_attempts = (
        db.query(TestSessionRecord)
        .filter(
            TestSessionRecord.candidate_id == candidate.id,
            TestSessionRecord.startup_slug == payload.startup_slug,
            TestSessionRecord.weak_match.is_(False),
        )
        .first()
        is not None
    )

    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)
    effective_used_dispute = bool(payload.used_dispute or gate_via_dispute)
    interest_domains = list(candidate.interest_domains or [])
    project_domains = load_candidate_project_domains(db, candidate.id)

    prior_attempts_count = (
        db.query(TestSessionRecord)
        .filter(
            TestSessionRecord.candidate_id == candidate.id,
            TestSessionRecord.startup_slug == payload.startup_slug,
        )
        .count()
    )
    attempt_num = prior_attempts_count + 1

    # Requirement 1: Persist fit and the question set per (candidate, startup, attempt); do not recompute on reload.
    persisted_fit_qset = load_persisted_fit_and_qset(candidate.id, payload.startup_slug, attempt=attempt_num)
    if persisted_fit_qset is not None:
        fit, qset = persisted_fit_qset
    else:
        t0 = time.monotonic()
        try:
            with (
                scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"),
                scoped_llm_cache_read(not has_prior_attempts),
                scoped_llm_stage("session_questions"),
            ):
                qset = generate_questions(
                    fit,
                    startup,
                    report=report,
                    github=github,
                    interest_domains=interest_domains,
                    project_domains=project_domains,
                )
                save_persisted_fit_and_qset(candidate.id, payload.startup_slug, attempt_num, fit, qset)
                record_telemetry_event(
                    {
                        "kind": "stage_end",
                        "stage": "session_questions",
                        "model": qset.model,
                        "verifier_model": qset.verifier_model,
                        "llm_calls": qset.llm_calls,
                        "elapsed_s": round(time.monotonic() - t0, 4),
                    }
                )
        except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
            _raise_upstream_503("question generation", err, candidate_id=candidate.id)

    now_iso = datetime.now(timezone.utc).isoformat()
    started = {q.id: now_iso for q in qset.questions}

    rec = TestSessionRecord(
        candidate_id=candidate.id,
        startup_slug=startup.slug,
        weak_match=qset.weak_match,
        weak_match_reason=qset.reason,
        closest_verified_work=qset.closest_verified_work,
        questions=[q.model_dump() for q in qset.questions],
        answers={},
        followups={},
        followup_answers={},
        scores=[],
        total=0.0 if qset.weak_match else None,
        passed=False,
        used_dispute=effective_used_dispute,
        seconds_per_question={},
        question_started_at=started,
        model=f"{qset.model} / {qset.verifier_model}" if qset.verifier_model else qset.model,
        prompt_version=qset.prompt_version,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)

    threshold = (
        settings.min_test_score_with_dispute
        if effective_used_dispute
        else settings.min_test_score
    )
    attempt_number = prior_attempts_count if qset.weak_match else attempt_num
    return {
        "session_id": rec.id,
        "candidate_id": rec.candidate_id,
        "startup_slug": rec.startup_slug,
        "startup_domain": startup.domain,
        "interest_domains": interest_domains,
        "weak_match": qset.weak_match,
        "reason": qset.reason,
        "closest_verified_work": qset.closest_verified_work,
        "in_domain_verified_projects": qset.in_domain_verified_projects,
        "domain_message": qset.domain_message,
        "in_domain_pairs": qset.in_domain_pairs,
        "transferable_pairs": qset.transferable_pairs,
        "questions": [q.model_dump() for q in qset.questions],
        "candidates_generated": qset.candidates_generated,
        "questions_verified": qset.questions_verified,
        "questions_dropped": qset.questions_dropped,
        "used_dispute": effective_used_dispute,
        "required_score": threshold,
        "attempt_number": attempt_number,
        "prompt_version": rec.prompt_version,
    }


@router.post("/{session_id}/answer")
def submit_answer(
    session_id: str,
    payload: AnswerSubmit,
    current_candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _get_owned_session_or_404(db, session_id, current_candidate.id)
    if rec.weak_match or not rec.questions:
        raise HTTPException(
            status_code=400,
            detail="Cannot submit answers for a weak_match session with no questions.",
        )

    questions = [Question.model_validate(q) for q in rec.questions]
    target_q = next((q for q in questions if q.id == payload.question_id), None)
    if target_q is None:
        raise HTTPException(status_code=404, detail=f"Question '{payload.question_id}' not found in session {session_id}")

    err_msg = _validate_answer_length(payload.answer)
    if err_msg is not None:
        raise HTTPException(status_code=400, detail=err_msg)

    t0 = time.monotonic()
    try:
        with (
            scoped_llm_cache_dir(candidate_cache_dir(rec.candidate_id) / "llm"),
            scoped_llm_stage("followup_gen"),
        ):
            followup = generate_followup(target_q, payload.answer)
            record_telemetry_event(
                {
                    "kind": "stage_end",
                    "stage": "followup_gen",
                    "model": settings.SCORER_MODEL,
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }
            )
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        _raise_upstream_503("followup generation", err, candidate_id=rec.candidate_id)

    started = dict(rec.question_started_at or {})
    elapsed = _elapsed_seconds(started, payload.question_id)
    time_limit_sec = float(target_q.time_limit_minutes * 60)
    if elapsed > (time_limit_sec + 30.0):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Time limit of {target_q.time_limit_minutes} minutes exceeded for question "
                f"'{payload.question_id}' ({elapsed:.1f}s elapsed)."
            ),
        )
    now_iso = datetime.now(timezone.utc).isoformat()
    started[f"{payload.question_id}_followup"] = now_iso

    rec.question_started_at = started
    rec.seconds_per_question = {**(rec.seconds_per_question or {}), payload.question_id: elapsed}
    rec.answers = {**(rec.answers or {}), payload.question_id: payload.answer}
    rec.followups = {**(rec.followups or {}), payload.question_id: followup}
    db.commit()

    return {
        "session_id": rec.id,
        "question_id": payload.question_id,
        "followup": followup,
    }


@router.post("/{session_id}/followup")
def submit_followup(
    session_id: str,
    payload: AnswerSubmit,
    current_candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _get_owned_session_or_404(db, session_id, current_candidate.id)
    if rec.weak_match or not rec.questions:
        raise HTTPException(
            status_code=400,
            detail="Cannot submit follow-up for a weak_match session with no questions.",
        )

    questions = [Question.model_validate(q) for q in rec.questions]
    target_q = next((q for q in questions if q.id == payload.question_id), None)
    if target_q is None:
        raise HTTPException(status_code=404, detail=f"Question '{payload.question_id}' not found in session {session_id}")

    answers = dict(rec.answers or {})
    if payload.question_id not in answers:
        raise HTTPException(
            status_code=400,
            detail=f"Initial answer for '{payload.question_id}' must be submitted before follow-up.",
        )

    err_msg = _validate_answer_length(payload.answer)
    if err_msg is not None:
        raise HTTPException(status_code=400, detail=err_msg)

    started = dict(rec.question_started_at or {})
    fu_key = f"{payload.question_id}_followup"
    elapsed = _elapsed_seconds(started, fu_key)
    fu_time_limit_sec = float(min(target_q.time_limit_minutes, 10) * 60)
    if elapsed > (fu_time_limit_sec + 30.0):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Time limit exceeded for follow-up on question "
                f"'{payload.question_id}' ({elapsed:.1f}s elapsed)."
            ),
        )
    rec.seconds_per_question = {**(rec.seconds_per_question or {}), fu_key: elapsed}
    rec.followup_answers = {**(rec.followup_answers or {}), payload.question_id: payload.answer}

    t0 = time.monotonic()
    try:
        with (
            scoped_llm_cache_dir(candidate_cache_dir(rec.candidate_id) / "llm"),
            scoped_llm_stage("answer_score"),
        ):
            evaluated, _, _ = _score_session_record(db, rec)
            record_telemetry_event(
                {
                    "kind": "stage_end",
                    "stage": "answer_score",
                    "model": evaluated.model,
                    "llm_calls": evaluated.llm_calls,
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }
            )
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        db.rollback()
        _raise_upstream_503("session scoring", err, candidate_id=rec.candidate_id)

    db.commit()
    q_score = next((s for s in evaluated.scores if s.question_id == payload.question_id), None)
    threshold = (
        settings.min_test_score_with_dispute
        if rec.used_dispute
        else settings.min_test_score
    )
    return {
        "session_id": rec.id,
        "question_id": payload.question_id,
        "score": q_score.score if q_score else 0.0,
        "followup_score": q_score.followup_score if q_score else 0.0,
        "combined_score": q_score.combined_score if q_score else 0.0,
        "total": evaluated.total,
        "passed": evaluated.passed,
        "used_dispute": rec.used_dispute,
        "required_score": threshold,
    }


@router.get("/{session_id}/result")
def get_session_result(
    session_id: str,
    current_candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _get_owned_session_or_404(db, session_id, current_candidate.id)
    if rec.questions and rec.answers:
        t0 = time.monotonic()
        try:
            with (
                scoped_llm_cache_dir(candidate_cache_dir(rec.candidate_id) / "llm"),
                scoped_llm_stage("answer_score"),
            ):
                evaluated, _, _ = _score_session_record(db, rec)
                record_telemetry_event(
                    {
                        "kind": "stage_end",
                        "stage": "answer_score_result",
                        "model": evaluated.model,
                        "llm_calls": evaluated.llm_calls,
                        "elapsed_s": round(time.monotonic() - t0, 4),
                    }
                )
        except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
            db.rollback()
            _raise_upstream_503("session result scoring", err, candidate_id=rec.candidate_id)
        db.commit()
        scores_out = [s.model_dump() for s in evaluated.scores]
        total_out = evaluated.total
        passed_out = evaluated.passed
        prompt_out = evaluated.prompt_version
    else:
        scores_out = rec.scores or []
        total_out = rec.total if rec.total is not None else 0.0
        passed_out = bool(rec.passed)
        prompt_out = rec.prompt_version or SCORER_PROMPT_VERSION

    threshold = settings.min_test_score_with_dispute if rec.used_dispute else settings.min_test_score
    return {
        "session_id": rec.id,
        "candidate_id": rec.candidate_id,
        "startup_slug": rec.startup_slug,
        "weak_match": rec.weak_match,
        "questions": rec.questions or [],
        "answers": rec.answers or {},
        "followups": rec.followups or {},
        "followup_answers": rec.followup_answers or {},
        "scores": scores_out,
        "total": total_out,
        "passed": passed_out,
        "used_dispute": rec.used_dispute,
        "required_score": threshold,
        "seconds_per_question": rec.seconds_per_question or {},
        "prompt_version": prompt_out,
    }


@router.post("/{session_id}/unlock")
def unlock_founder(
    session_id: str,
    candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _get_owned_session_or_404(db, session_id, candidate.id)

    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    repo_gate = bool(rep_rec and rep_rec.evidence_gate_passed)
    gate_via_dispute, _ = compute_dispute_gate(db, candidate.id, repo_gate)

    if not (repo_gate or gate_via_dispute):
        raise HTTPException(
            status_code=403,
            detail="Unlock denied: neither the evidence gate nor the dispute gate has passed.",
        )

    if rec.weak_match or not rec.questions or not rec.answers:
        raise HTTPException(
            status_code=403,
            detail="Unlock denied: session has not been completed and passed.",
        )

    try:
        with scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"):
            evaluated, repo_gate, gate_via_dispute = _score_session_record(db, rec)
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        db.rollback()
        _raise_upstream_503("unlock verification", err)
    db.commit()
    if not evaluated.passed:
        threshold = settings.min_test_score_with_dispute if rec.used_dispute else settings.min_test_score
        raise HTTPException(
            status_code=403,
            detail=f"Unlock denied: session score {evaluated.total:.4f} is below required {threshold:.2f}.",
        )

    startup = load_startup_profile(rec.startup_slug)
    if startup is None:
        raise HTTPException(status_code=404, detail=f"Startup '{rec.startup_slug}' not found")

    gh_rec = (
        db.query(GitHubProfileRecord)
        .filter(GitHubProfileRecord.candidate_id == candidate.id)
        .order_by(GitHubProfileRecord.id.desc())
        .first()
    )
    fit_rec = (
        db.query(FitResultRecord)
        .filter(
            FitResultRecord.candidate_id == candidate.id,
            FitResultRecord.startup_slug == rec.startup_slug,
        )
        .order_by(FitResultRecord.id.desc())
        .first()
    )
    report = EvidenceReport.model_validate(rep_rec.report_data) if rep_rec else None
    disclosure = build_founder_disclosure(db, candidate, report, gh_rec, fit_rec=fit_rec)

    unlock = UnlockRecord(
        candidate_id=candidate.id,
        session_id=rec.id,
        startup_slug=rec.startup_slug,
    )
    db.add(unlock)
    db.commit()
    db.refresh(unlock)

    return {
        "unlocked": True,
        "candidate_id": candidate.id,
        "startup_slug": rec.startup_slug,
        "used_dispute": rec.used_dispute,
        "gate_path": "dispute" if gate_via_dispute else "evidence",
        "founder": startup.founder.model_dump(),
        "verified_projects": disclosure["verified_projects"],
        "disputed_projects": disclosure["disputed_projects"],
        "email_attribution": disclosure["email_attribution"],
        "project_domain_tags": disclosure["project_domain_tags"],
        "domain_weights": disclosure["domain_weights"],
        "unlocked_at": unlock.created_at.isoformat(),
    }


def _require_unlocked_session(db: Session, session_id: str, candidate_id: str) -> TestSessionRecord:
    rec = _get_owned_session_or_404(db, session_id, candidate_id)
    if rec.weak_match or not rec.passed:
        raise HTTPException(
            status_code=403,
            detail="Outreach draft requires a passed assessment session.",
        )
    unlocked = (
        db.query(UnlockRecord)
        .filter(
            UnlockRecord.candidate_id == candidate_id,
            UnlockRecord.startup_slug == rec.startup_slug,
            (UnlockRecord.session_id == rec.id) | (UnlockRecord.session_id.is_(None)),
        )
        .order_by(UnlockRecord.id.desc())
        .first()
    )
    if unlocked is None:
        raise HTTPException(
            status_code=403,
            detail="Unlock founder contact for this session before generating an outreach draft.",
        )
    return rec


def _collect_outreach_context(db: Session, candidate: Candidate, rec: TestSessionRecord) -> dict:
    rep_rec = (
        db.query(EvidenceReportRecord)
        .filter(EvidenceReportRecord.candidate_id == candidate.id)
        .order_by(EvidenceReportRecord.id.desc())
        .first()
    )
    if rep_rec is None:
        raise HTTPException(status_code=400, detail="No evidence report found for candidate.")
    report = EvidenceReport.model_validate(rep_rec.report_data)
    startup = load_startup_profile(rec.startup_slug)
    if startup is None:
        raise HTTPException(status_code=404, detail=f"Startup '{rec.startup_slug}' not found")

    questions = [Question.model_validate(q) for q in (rec.questions or [])]
    answers = dict(rec.answers or {})
    followup_answers = dict(rec.followup_answers or {})
    scores_by_q = {
        str(entry.get("question_id")): entry
        for entry in (rec.scores or [])
        if isinstance(entry, dict) and entry.get("question_id")
    }
    passed_answers: list[dict] = []
    for q in questions:
        ans = (answers.get(q.id) or "").strip()
        if not ans:
            continue
        sc = scores_by_q.get(q.id, {})
        comb = sc.get("combined_score", sc.get("score"))
        passed_answers.append(
            {
                "question_id": q.id,
                "project_name": q.project_name,
                "question_text": q.text,
                "answer": ans,
                "followup_answer": (followup_answers.get(q.id) or "").strip() or None,
                "combined_score": comb,
            }
        )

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
            for edu in resume.education:
                if edu.institution:
                    forbidden_terms.append(edu.institution)
            for exp in resume.experience:
                if exp.company:
                    forbidden_terms.append(exp.company)
        except ValueError:
            pass

    return {
        "report": report,
        "startup": startup,
        "passed_answers": passed_answers,
        "disputed_project_names": disputed_names,
        "forbidden_personal_terms": forbidden_terms,
    }


def _serialize_outreach_draft(rec: OutreachDraftRecord) -> dict:
    # Strictly exclude founder email from outreach draft responses and mailto URI.
    return {
        "id": rec.id,
        "session_id": rec.session_id,
        "candidate_id": rec.candidate_id,
        "startup_slug": rec.startup_slug,
        "subject": rec.subject,
        "draft_text": rec.draft_text,
        "copy_ready_text": build_copy_ready_text(rec.subject, rec.draft_text),
        "mailto_link": build_mailto_link(rec.subject, rec.draft_text),
        "word_count": count_words(rec.draft_text),
        "max_words": settings.outreach_max_words,
        "cited_facts": list(rec.cited_facts or []),
        "hard_problem_id": rec.hard_problem_id,
        "model": rec.model,
        "prompt_version": rec.prompt_version,
        "updated_at": rec.updated_at.isoformat() if rec.updated_at else rec.created_at.isoformat(),
    }


@router.post("/{session_id}/outreach-draft")
def create_outreach_draft(
    session_id: str,
    payload: OutreachDraftRequest | None = None,
    candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _require_unlocked_session(db, session_id, candidate.id)
    ctx = _collect_outreach_context(db, candidate, rec)
    proof_card_url = payload.proof_card_url if payload else None

    t0 = time.monotonic()
    try:
        with (
            scoped_llm_cache_dir(candidate_cache_dir(candidate.id) / "llm"),
            scoped_llm_stage("outreach_draft"),
        ):
            result = draft_outreach(
                report=ctx["report"],
                startup=ctx["startup"],
                passed_answers=ctx["passed_answers"],
                disputed_project_names=ctx["disputed_project_names"],
                forbidden_personal_terms=ctx["forbidden_personal_terms"],
                proof_card_url=proof_card_url,
            )
            record_telemetry_event(
                {
                    "kind": "stage_end",
                    "stage": "outreach_draft",
                    "model": result["model"],
                    "elapsed_s": round(time.monotonic() - t0, 4),
                }
            )
    except OutreachValidationError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    except (genai_errors.APIError, httpx.HTTPError, TimeoutError, ValueError) as err:
        _raise_upstream_503("outreach draft generation", err, candidate_id=candidate.id)

    existing = (
        db.query(OutreachDraftRecord)
        .filter(
            OutreachDraftRecord.candidate_id == candidate.id,
            OutreachDraftRecord.session_id == rec.id,
        )
        .first()
    )
    now = utcnow()
    if existing is None:
        existing = OutreachDraftRecord(
            candidate_id=candidate.id,
            session_id=rec.id,
            startup_slug=rec.startup_slug,
            subject=result["subject"],
            draft_text=result["draft_text"],
            cited_facts=result["cited_facts"],
            hard_problem_id=result.get("hard_problem_id"),
            model=result["model"],
            prompt_version=result["prompt_version"],
            created_at=now,
            updated_at=now,
        )
        db.add(existing)
    else:
        existing.subject = result["subject"]
        existing.draft_text = result["draft_text"]
        existing.cited_facts = result["cited_facts"]
        existing.hard_problem_id = result.get("hard_problem_id")
        existing.model = result["model"]
        existing.prompt_version = result["prompt_version"]
        existing.updated_at = now
    db.commit()
    db.refresh(existing)
    return _serialize_outreach_draft(existing)


@router.get("/{session_id}/outreach-draft")
def get_outreach_draft(
    session_id: str,
    candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _require_unlocked_session(db, session_id, candidate.id)
    draft = (
        db.query(OutreachDraftRecord)
        .filter(
            OutreachDraftRecord.candidate_id == candidate.id,
            OutreachDraftRecord.session_id == rec.id,
        )
        .first()
    )
    if draft is None:
        raise HTTPException(status_code=404, detail="No outreach draft exists yet for this session.")
    return _serialize_outreach_draft(draft)


@router.patch("/{session_id}/outreach-draft")
def update_outreach_draft(
    session_id: str,
    payload: OutreachDraftUpdate,
    candidate: Candidate = Depends(require_authenticated_candidate),
    db: Session = Depends(get_db),
):
    rec = _require_unlocked_session(db, session_id, candidate.id)
    ctx = _collect_outreach_context(db, candidate, rec)
    existing = (
        db.query(OutreachDraftRecord)
        .filter(
            OutreachDraftRecord.candidate_id == candidate.id,
            OutreachDraftRecord.session_id == rec.id,
        )
        .first()
    )
    try:
        validated = validate_outreach_draft(
            subject=payload.subject,
            draft_text=payload.draft_text,
            report=ctx["report"],
            startup=ctx["startup"],
            passed_answers=ctx["passed_answers"],
            disputed_project_names=ctx["disputed_project_names"],
            forbidden_personal_terms=ctx["forbidden_personal_terms"],
            cited_facts=list(existing.cited_facts or []) if existing else [],
            hard_problem_id=existing.hard_problem_id if existing else None,
            require_cited_facts=False,
        )
    except OutreachValidationError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err

    now = utcnow()
    if existing is None:
        existing = OutreachDraftRecord(
            candidate_id=candidate.id,
            session_id=rec.id,
            startup_slug=rec.startup_slug,
            subject=validated["subject"],
            draft_text=validated["draft_text"],
            cited_facts=[],
            hard_problem_id=None,
            model="candidate-edited",
            prompt_version="v1",
            created_at=now,
            updated_at=now,
        )
        db.add(existing)
    else:
        existing.subject = validated["subject"]
        existing.draft_text = validated["draft_text"]
        existing.updated_at = now
    db.commit()
    db.refresh(existing)
    return _serialize_outreach_draft(existing)
