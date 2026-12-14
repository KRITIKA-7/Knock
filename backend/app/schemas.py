from enum import Enum
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from backend.app.services.domain_taxonomy import get_domain_slugs, get_selectable_domain_slugs

ClaimType = Literal[
    "technology",
    "numeric_metric",
    "feature",
    "deployment",
    "timeline",
    "other",
]


class Claim(BaseModel):
    text: str
    type: ClaimType
    source_excerpt: str
    ambiguous: bool = False


class EducationItem(BaseModel):
    institution: str
    degree: str | None = None
    year: str | None = None


class ExperienceItem(BaseModel):
    company: str
    role: str
    duration: str | None = None
    claims: list[Claim] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)


class ProjectItem(BaseModel):
    name: str
    description: str
    technologies: list[str] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    links: list[str] = Field(default_factory=list)


class ResumeProfile(BaseModel):
    name: str | None = None
    skills: list[str] = Field(default_factory=list)
    education: list[EducationItem] = Field(default_factory=list)
    experience: list[ExperienceItem] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)


class UnlinkedIdentity(BaseModel):
    name: str
    email: str | None = None


class RepoEvidence(BaseModel):
    name: str
    full_name: str
    owner_login: str = ""
    owner_matches_user: bool = False
    url: str
    description: str | None = None
    homepage: str | None = None
    is_fork: bool = False
    parent_full_name: str | None = None
    commits_ahead_of_parent: int | None = None
    languages: dict[str, int] = Field(default_factory=dict)
    topics: list[str] = Field(default_factory=list)
    stars: int = 0
    readme_excerpt: str | None = None
    file_tree: list[str] = Field(default_factory=list)
    file_tree_truncated: bool = False
    total_file_count: int = 0
    dependencies: list[str] = Field(default_factory=list)
    user_commit_count: int = 0
    github_linked_commit_count: int = 0
    unlinked_commit_count: int = 0
    unlinked_identities: list[UnlinkedIdentity] = Field(default_factory=list)
    other_author_count: int = 0
    confirmed_email_commit_count: int = 0
    candidate_confirmed_commit_count: int = 0
    total_commit_count: int = 0
    commit_share: float | None = None
    first_commit_at: str | None = None
    last_commit_at: str | None = None
    active_days: int = 0
    largest_commit_share: float | None = None
    raw_largest_commit_share: float | None = None
    merged_prs_to_parent: int | None = None
    source: Literal["resume_link", "recent_list"]
    fetch_error: str | None = None


class GitHubProfile(BaseModel):
    username: str
    repos: list[RepoEvidence] = Field(default_factory=list)
    fetched_at: str

    @model_validator(mode="after")
    def _populate_repo_ownership(self) -> "GitHubProfile":
        user_low = self.username.strip().lower()
        for repo in self.repos:
            if not repo.owner_login and "/" in repo.full_name:
                repo.owner_login = repo.full_name.split("/", 1)[0].strip()
            if "owner_matches_user" not in repo.model_fields_set and repo.owner_login and user_low:
                repo.owner_matches_user = repo.owner_login.lower() == user_low
            if repo.commit_share is None:
                if repo.total_commit_count > 0:
                    repo.commit_share = round(
                        repo.github_linked_commit_count / repo.total_commit_count,
                        6,
                    )
                else:
                    repo.commit_share = 0.0
        return self


class Verdict(str, Enum):
    STRONG = "STRONG"
    MODERATE = "MODERATE"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    UNSUPPORTED = "UNSUPPORTED"
    CONTRADICTED = "CONTRADICTED"


EvidenceKind = Literal[
    "dependency",
    "language",
    "file",
    "readme",
    "commit_stat",
    "homepage",
    "fetched_file",
]


class EvidenceRef(BaseModel):
    kind: EvidenceKind
    detail: str
    independent: bool = False


class ClaimResult(BaseModel):
    claim_text: str
    claim_type: ClaimType
    source_section: Literal["experience", "projects"]
    project_name: str
    matched_repo: str | None = None
    suggested_repo: str | None = None
    verdict: Verdict
    evidence: list[EvidenceRef] = Field(default_factory=list)
    checked: list[str] = Field(default_factory=list)
    reason: str
    signals: list[str] = Field(default_factory=list)
    candidate_action: str | None = None
    ref_relevance: str | None = None
    verification_answer: str | None = None
    not_owned: bool = False
    contribution_label: str | None = None
    verdict_cap: str | None = None
    capped_from: str | None = None
    commit_share: float | None = None
    model: str = ""


class ProjectSummary(BaseModel):
    project_name: str
    repo: str | None = None
    owner_matches_user: bool | None = None
    github_linked_commit_count: int | None = None
    total_commit_count: int | None = None
    commit_share: float | None = None
    verdict_cap: str | None = None
    contribution_label: str | None = None
    not_owned: bool = False
    counts: dict[str, int] = Field(default_factory=dict)
    strong_feature_claims: int = 0
    strong_independent_features: int = 0
    moderate_feature_claims: int = 0
    evidenced: bool = False
    evidenced_reason: str = ""


class EvidencedProject(BaseModel):
    project_name: str
    repo: str | None = None
    reason: str
    qualifying_claims: list[str] = Field(default_factory=list)
    qualifying_refs: list[EvidenceRef] = Field(default_factory=list)


class EvidenceReport(BaseModel):
    results: list[ClaimResult] = Field(default_factory=list)
    projects: list[ProjectSummary] = Field(default_factory=list)
    evidenced_projects: list[EvidencedProject] = Field(default_factory=list)
    evidence_gate_passed: bool = False
    min_linked_commits_foreign_repo: int | None = None
    min_foreign_commit_share: float | None = None
    llm_calls: int = 0
    fetch_file_calls: int = 0
    model: str
    prompt_version: str
    created_at: str


class HardProblem(BaseModel):
    id: str
    title: str
    description: str


class FounderContact(BaseModel):
    name: str
    role: str
    email: str | None = None
    x_handle: str | None = None
    linkedin: str | None = None


class DomainDefinition(BaseModel):
    slug: str
    name: str
    description: str
    adjacent: list[str] = Field(default_factory=list)


class StartupProfile(BaseModel):
    slug: str
    name: str
    one_liner: str
    domain: str
    tech_stack: list[str] = Field(default_factory=list)
    hard_problems: list[HardProblem] = Field(default_factory=list)
    founder: FounderContact
    founders: str | None = None
    started_in: str | None = None
    headquarters: str | None = None
    funding_stage: str | None = None
    investment: str | None = None
    lead_investors: str | None = None
    growth: str | None = None
    website: str | None = None
    current_project: str | None = None

    @field_validator("domain")
    @classmethod
    def _validate_domain_slug(cls, v: str) -> str:
        clean = (v or "").strip()
        if clean not in get_domain_slugs():
            raise ValueError(f"Unknown startup domain slug: {v!r}")
        return clean


class Question(BaseModel):
    id: str
    text: str
    project_name: str
    grounded_in: list[EvidenceRef] = Field(default_factory=list)
    startup_problem_id: str
    time_limit_minutes: int = 15
    context_chars: int = 0
    context_preview: str = ""
    angle: Literal["failure", "scaling", "alternative"] | None = None
    verification_verdict: Literal["YES", "PARTIAL"] | None = None
    verification_reason: str | None = None
    verification_quoted_lines: str | None = None
    verification_check_a: str | None = None
    verification_check_b: str | None = None
    verification_scenario_quote: str | None = None
    verification_problem_quote: str | None = None


class DroppedQuestion(BaseModel):
    id: str
    text: str
    project_name: str
    startup_problem_id: str
    cited_files: list[str] = Field(default_factory=list)
    verdict: str
    reason: str
    angle: str | None = None
    quoted_lines: str | None = None
    check_a: str | None = None
    check_b: str | None = None
    scenario_quote: str | None = None
    problem_quote: str | None = None


class QuestionSet(BaseModel):
    startup_slug: str
    questions: list[Question] = Field(default_factory=list)
    weak_match: bool = False
    reason: str | None = None
    closest_verified_work: list[str] = Field(default_factory=list)
    in_domain_verified_projects: int | None = None
    domain_message: str | None = None
    in_domain_pairs: int | None = None
    transferable_pairs: int | None = None
    candidates_generated: int = 0
    questions_verified: int = 0
    questions_dropped: int = 0
    dropped_questions: list[DroppedQuestion] = Field(default_factory=list)
    dropped_verdict_reasons: list[str] = Field(default_factory=list)
    withheld_questions: list[Question] = Field(default_factory=list)
    files_offered: list[str] = Field(default_factory=list)
    files_dropped: list[dict[str, str]] = Field(default_factory=list)
    pairs_considered: int = 0
    files_checked: int = 0
    files_dropped_commit: int = 0
    files_dropped_ranker: int = 0
    candidates_dropped_verifier: int = 0
    real_cause: str | None = None
    claim_level_reasons: list[str] = Field(default_factory=list)
    candidate_confirmed_files: list[str] = Field(default_factory=list)
    fetch_count: int = 0
    cached_fetches: int = 0
    llm_calls: int = 0
    model: str
    verifier_model: str | None = None
    prompt_version: str


RelationType = Literal["direct", "adjacent", "transferable"]


class FitMatch(BaseModel):
    project_name: str
    matched_repo: str | None = None
    startup_problem_id: str | None = None
    tech_overlap: list[str] = Field(default_factory=list)
    tech_overlap_sources: dict[str, str] = Field(default_factory=dict)
    relation: RelationType
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    explanation: str
    project_domains: list[str] = Field(default_factory=list)
    project_domain_relation: str | None = None
    project_domain_weight: float | None = None


class FitResult(BaseModel):
    startup_slug: str
    domain_fit: float = Field(ge=0.0, le=1.0)
    skill_fit: float = Field(ge=0.0, le=1.0)
    overall: float = Field(ge=0.0, le=1.0)
    base_overall: float | None = None
    interest_boost: float = 0.0
    ranking_score: float | None = None
    interest_match: bool = False
    interest_rank: int | None = None
    ranking_reason: str | None = None
    project_domain_weights: dict[str, dict] = Field(default_factory=dict)
    weak_match: bool = False
    matches: list[FitMatch] = Field(default_factory=list)
    tech_overlap_sources: dict[str, str] = Field(default_factory=dict)
    gaps: list[str] = Field(default_factory=list)
    llm_calls: int = 0
    model: str
    prompt_version: str


DimensionName = Literal[
    "specificity_to_own_design",
    "tradeoff_reasoning",
    "technical_correctness",
    "problem_understanding",
]


class DimensionScore(BaseModel):
    dimension: DimensionName
    score: int = Field(ge=0, le=3)
    reason: str
    quotes: list[str] = Field(default_factory=list, max_length=2)


class AnswerScore(BaseModel):
    question_id: str
    dimensions: list[DimensionScore] = Field(default_factory=list)
    generic_flags: list[str] = Field(default_factory=list)
    score: float = Field(ge=0.0, le=1.0)
    rejected_reason: str | None = None
    followup_score: float | None = Field(default=None, ge=0.0, le=1.0)
    combined_score: float | None = Field(default=None, ge=0.0, le=1.0)


class TestSession(BaseModel):
    startup_slug: str
    questions: list[Question] = Field(default_factory=list)
    answers: dict[str, str] = Field(default_factory=dict)
    followups: dict[str, str] = Field(default_factory=dict)
    followup_answers: dict[str, str] = Field(default_factory=dict)
    scores: list[AnswerScore] = Field(default_factory=list)
    total: float = Field(ge=0.0, le=1.0)
    passed: bool
    used_dispute: bool = False
    seconds_per_question: dict[str, float] = Field(default_factory=dict)
    llm_calls: int = 0
    model: str
    prompt_version: str


class CandidateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    processing_notice_accepted: bool
    data_consent: bool
    notice_version: str | None = None

    @field_validator("processing_notice_accepted", "data_consent", mode="before")
    @classmethod
    def _strict_bool_consent(cls, v: object) -> bool:
        if not isinstance(v, bool):
            raise ValueError("Flag must be an explicit boolean true or false")
        return v

    @field_validator("notice_version")
    @classmethod
    def _clean_notice_version(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            raise ValueError("notice_version must not be empty")
        return clean


class ConsentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    data_consent: bool
    processing_notice_accepted: bool | None = None
    notice_version: str | None = None

    @field_validator("data_consent", mode="before")
    @classmethod
    def _strict_bool_data_consent(cls, v: object) -> bool:
        if not isinstance(v, bool):
            raise ValueError("data_consent must be an explicit boolean true or false")
        return v

    @field_validator("processing_notice_accepted", mode="before")
    @classmethod
    def _strict_bool_notice(cls, v: object) -> bool | None:
        if v is not None and not isinstance(v, bool):
            raise ValueError("processing_notice_accepted must be an explicit boolean true or false")
        return v

    @field_validator("notice_version")
    @classmethod
    def _clean_notice_version(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            raise ValueError("notice_version must not be empty")
        return clean


class SessionCreate(BaseModel):
    candidate_id: str | None = None
    startup_slug: str
    used_dispute: bool = False

    @field_validator("candidate_id")
    @classmethod
    def _clean_candidate_id(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        if not clean:
            raise ValueError("candidate_id must not be empty")
        return clean


class AnswerSubmit(BaseModel):
    question_id: str
    answer: str


DisputeCategory = Literal[
    "PRIVATE_REPO",
    "CLIENT_WORK",
    "DIFFERENT_ACCOUNT",
    "CHECKER_MISSED_CONTEXT",
]


class DisputeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_name: str
    category: DisputeCategory
    explanation: str
    links: list[str] = Field(default_factory=list, max_length=3)
    claimed_emails: list[str] = Field(default_factory=list)

    @field_validator("project_name")
    @classmethod
    def _clean_project_name(cls, v: str) -> str:
        clean = v.strip()
        if not clean:
            raise ValueError("project_name must not be empty")
        return clean

    @field_validator("explanation")
    @classmethod
    def _validate_explanation(cls, v: str) -> str:
        clean = v.strip()
        if len(clean) < 200 or len(clean) > 1500:
            raise ValueError("explanation must be between 200 and 1500 characters")
        return clean

    @field_validator("links")
    @classmethod
    def _clean_links(cls, v: list[str]) -> list[str]:
        cleaned = [item.strip() for item in v if isinstance(item, str) and item.strip()]
        if len(cleaned) != len(v):
            raise ValueError("links entries must be non-empty strings")
        if len(cleaned) > 3:
            raise ValueError("at most 3 links are allowed")
        return cleaned

    @field_validator("claimed_emails")
    @classmethod
    def _clean_claimed_emails(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for item in v:
            clean = (item or "").strip().lower()
            if not clean or "@" not in clean:
                raise ValueError("each claimed email must be a valid email address")
            if clean not in seen:
                seen.add(clean)
                out.append(clean)
        return out

    @model_validator(mode="after")
    def _check_category_fields(self) -> "DisputeCreate":
        if self.claimed_emails and self.category != "DIFFERENT_ACCOUNT":
            raise ValueError("claimed_emails is only allowed for DIFFERENT_ACCOUNT disputes")
        if self.category == "DIFFERENT_ACCOUNT" and not self.claimed_emails:
            raise ValueError("DIFFERENT_ACCOUNT disputes require claimed_emails")
        return self


class DisputeAnswerSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str

    @field_validator("answer")
    @classmethod
    def _clean_answer(cls, v: str) -> str:
        return (v or "").strip()


def _validate_domain_slug_list(raw: list[str], min_items: int, max_items: int, label: str) -> list[str]:
    valid = get_selectable_domain_slugs()
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError(f"{label} entries must be domain slug strings")
        slug = item.strip()
        if not slug:
            raise ValueError(f"{label} must not contain empty slugs")
        if slug not in valid:
            raise ValueError(f"Unknown domain slug in {label}: {slug!r}")
        if slug in seen:
            raise ValueError(f"Duplicate domain slug in {label}: {slug!r}")
        seen.add(slug)
        out.append(slug)
    if len(out) < min_items or len(out) > max_items:
        raise ValueError(f"{label} must contain between {min_items} and {max_items} domain slug(s)")
    return out


class CandidateInterestsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    interest_domains: list[str]

    @field_validator("interest_domains")
    @classmethod
    def _validate_interests(cls, v: list[str]) -> list[str]:
        return _validate_domain_slug_list(v, min_items=1, max_items=3, label="interest_domains")


DomainEvidenceKind = Literal["language", "dependency", "topic", "readme", "file"]


class ProjectDomainEvidence(BaseModel):
    kind: DomainEvidenceKind
    detail: str


class ProjectDomainTag(BaseModel):
    domain: str
    evidence: list[ProjectDomainEvidence] = Field(default_factory=list)
    source: Literal["llm-tagged", "candidate-corrected", "candidate-corrected, unverified", "llm"] = "llm-tagged"


class ProjectDomainAssignment(BaseModel):
    project_name: str
    matched_repo: str | None = None
    domains: list[str] = Field(default_factory=list)
    tags: list[ProjectDomainTag] = Field(default_factory=list)
    source: Literal["llm-tagged", "candidate-corrected", "candidate-corrected, unverified", "llm"] = "llm-tagged"
    model: str = ""
    prompt_version: str = ""


class DomainTaggingResult(BaseModel):
    projects: list[ProjectDomainAssignment] = Field(default_factory=list)
    llm_calls: int = 0
    model: str
    prompt_version: str


class ProjectDomainCorrectionTag(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain: str
    evidence: list[ProjectDomainEvidence] = Field(default_factory=list)


class ProjectDomainsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tags: list[ProjectDomainCorrectionTag] | None = None
    domains: list[str] | None = None
    evidence: list[ProjectDomainEvidence] | None = None

    def normalized_tags(self) -> list[ProjectDomainCorrectionTag]:
        if self.tags is not None:
            return list(self.tags)
        if self.domains is not None:
            shared = list(self.evidence or [])
            return [
                ProjectDomainCorrectionTag(domain=d, evidence=list(shared))
                for d in self.domains
            ]
        return []


class LLMOutreachDraft(BaseModel):
    subject: str
    draft: str
    cited_facts: list[str] = Field(default_factory=list)
    hard_problem_id: str | None = None


class OutreachDraftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    proof_card_url: str | None = None


class OutreachDraftUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    draft_text: str

    @field_validator("subject", "draft_text")
    @classmethod
    def _non_empty_text(cls, v: str) -> str:
        clean = (v or "").strip()
        if not clean:
            raise ValueError("Field must not be empty")
        return clean


class ProofCardCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    approve: bool = False
    preview_digest: str | None = None

    @field_validator("session_id")
    @classmethod
    def _clean_session_id(cls, v: str) -> str:
        clean = (v or "").strip()
        if not clean:
            raise ValueError("session_id must not be empty")
        return clean

    @field_validator("preview_digest")
    @classmethod
    def _clean_preview_digest(cls, v: str | None) -> str | None:
        if v is None:
            return None
        clean = v.strip()
        return clean or None
