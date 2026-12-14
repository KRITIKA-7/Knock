from datetime import datetime, timezone
import uuid
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import relationship
from backend.app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Candidate(Base):
    __tablename__ = "candidates"

    id = Column(String(36), primary_key=True, index=True, default=new_uuid)
    github_user_id = Column(Integer, unique=True, index=True, nullable=False)
    github_username = Column(String, index=True, nullable=False)
    verified_emails = Column(JSON, nullable=False, default=list)
    candidate_confirmed_emails = Column(JSON, nullable=False, default=list)
    interest_domains = Column(JSON, nullable=False, default=list)
    tag_correction_count = Column(Integer, nullable=False, default=0)
    session_version = Column(String(36), nullable=True)
    processing_notice_accepted = Column(Boolean, nullable=False, default=False)
    processing_notice_accepted_at = Column(DateTime, nullable=True)
    notice_version = Column(String, nullable=True)
    data_consent = Column(Boolean, nullable=False, default=False)
    consent_at = Column(DateTime, nullable=True)
    consent_withdrawn_at = Column(DateTime, nullable=True)
    analysis_status = Column(String, nullable=True)
    failing_stage = Column(String, nullable=True)
    analysis_error = Column(Text, nullable=True)
    analysis_updated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    resumes = relationship("ResumeProfileRecord", back_populates="candidate", cascade="all, delete-orphan")
    github_profiles = relationship("GitHubProfileRecord", back_populates="candidate", cascade="all, delete-orphan")
    evidence_reports = relationship("EvidenceReportRecord", back_populates="candidate", cascade="all, delete-orphan")
    fit_results = relationship("FitResultRecord", back_populates="candidate", cascade="all, delete-orphan")
    test_sessions = relationship("TestSessionRecord", back_populates="candidate", cascade="all, delete-orphan")
    unlocks = relationship("UnlockRecord", back_populates="candidate", cascade="all, delete-orphan")
    disputes = relationship("DisputeRecord", back_populates="candidate", cascade="all, delete-orphan")
    project_domain_tags = relationship("ProjectDomainTagRecord", back_populates="candidate", cascade="all, delete-orphan")
    outreach_drafts = relationship("OutreachDraftRecord", back_populates="candidate", cascade="all, delete-orphan")
    proof_cards = relationship("ProofCardRecord", back_populates="candidate", cascade="all, delete-orphan")
    on_demand_fit_scores = relationship("OnDemandFitRecord", back_populates="candidate", cascade="all, delete-orphan")


class ResumeProfileRecord(Base):
    __tablename__ = "resume_profiles"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    raw_text = Column(Text, nullable=False)
    parsed_profile = Column(JSON, nullable=False)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="resumes")


class GitHubProfileRecord(Base):
    __tablename__ = "github_profiles"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    username = Column(String, nullable=False)
    profile_data = Column(JSON, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="github_profiles")


class EvidenceReportRecord(Base):
    __tablename__ = "evidence_reports"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    report_data = Column(JSON, nullable=False)
    evidence_gate_passed = Column(Boolean, nullable=False, default=False)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="evidence_reports")


class FitResultRecord(Base):
    __tablename__ = "fit_results"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    startup_slug = Column(String, nullable=False, index=True)
    domain_fit = Column(Float, nullable=False)
    skill_fit = Column(Float, nullable=False)
    overall = Column(Float, nullable=False)
    weak_match = Column(Boolean, nullable=False, default=False)
    fit_data = Column(JSON, nullable=False)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="fit_results")


class TestSessionRecord(Base):
    __tablename__ = "test_sessions"

    id = Column(String(36), primary_key=True, index=True, default=new_uuid)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    startup_slug = Column(String, nullable=False, index=True)
    weak_match = Column(Boolean, nullable=False, default=False)
    weak_match_reason = Column(Text, nullable=True)
    closest_verified_work = Column(JSON, nullable=False, default=list)
    questions = Column(JSON, nullable=False, default=list)
    answers = Column(JSON, nullable=False, default=dict)
    followups = Column(JSON, nullable=False, default=dict)
    followup_answers = Column(JSON, nullable=False, default=dict)
    scores = Column(JSON, nullable=False, default=list)
    total = Column(Float, nullable=True)
    passed = Column(Boolean, nullable=False, default=False)
    used_dispute = Column(Boolean, nullable=False, default=False)
    seconds_per_question = Column(JSON, nullable=False, default=dict)
    question_started_at = Column(JSON, nullable=False, default=dict)
    proof_preview_digest = Column(String(64), nullable=True)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="test_sessions")


class UnlockRecord(Base):
    __tablename__ = "unlocks"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(36), nullable=True, index=True)
    startup_slug = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="unlocks")


class DisputeRecord(Base):
    __tablename__ = "disputes"

    id = Column(String(36), primary_key=True, index=True, default=new_uuid)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    project_name = Column(String, nullable=False)
    category = Column(String, nullable=False)
    explanation = Column(Text, nullable=False)
    links = Column(JSON, nullable=False, default=list)
    claimed_emails = Column(JSON, nullable=False, default=list)
    status = Column(String, nullable=False, default="pending_followup")
    followup_question = Column(Text, nullable=True)
    followup_answer = Column(Text, nullable=True)
    followup_score = Column(Float, nullable=True)
    followup_feedback = Column(JSON, nullable=True)
    regeneration_count = Column(Integer, nullable=False, default=0)
    question_history = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)

    candidate = relationship("Candidate", back_populates="disputes")


class ProjectDomainTagRecord(Base):
    __tablename__ = "project_domain_tags"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    project_name = Column(String, nullable=False)
    matched_repo = Column(String, nullable=True)
    domains = Column(JSON, nullable=False, default=list)
    tags = Column(JSON, nullable=False, default=list)
    source = Column(String, nullable=False, default="llm-tagged")
    llm_domains = Column(JSON, nullable=False, default=list)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="project_domain_tags")


class OutreachDraftRecord(Base):
    __tablename__ = "outreach_drafts"

    id = Column(String(36), primary_key=True, index=True, default=new_uuid)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(36), ForeignKey("test_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    startup_slug = Column(String, nullable=False, index=True)
    subject = Column(String, nullable=False)
    draft_text = Column(Text, nullable=False)
    cited_facts = Column(JSON, nullable=False, default=list)
    hard_problem_id = Column(String, nullable=True)
    model = Column(String, nullable=False)
    prompt_version = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow, nullable=False)
    updated_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="outreach_drafts")


class ProofCardRecord(Base):
    __tablename__ = "proof_cards"

    id = Column(String(36), primary_key=True, index=True, default=new_uuid)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(String(36), nullable=False, index=True)
    startup_slug = Column(String, nullable=False, index=True)
    token = Column(String(128), unique=True, index=True, nullable=False)
    snapshot_data = Column(JSON, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    view_count = Column(Integer, nullable=False, default=0)
    last_viewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow, nullable=False)

    candidate = relationship("Candidate", back_populates="proof_cards")


class OnDemandFitRecord(Base):
    __tablename__ = "on_demand_fit_scores"

    id = Column(Integer, primary_key=True, index=True)
    candidate_id = Column(String(36), ForeignKey("candidates.id", ondelete="CASCADE"), nullable=False, index=True)
    startup_slug = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow, nullable=False, index=True)

    candidate = relationship("Candidate", back_populates="on_demand_fit_scores")
