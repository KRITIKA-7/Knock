from pathlib import Path

_INSTALLED = False


def install_offline_stubs(use_fixture_startups: bool = True) -> None:
    global _INSTALLED
    if _INSTALLED:
        return
    _INSTALLED = True
    from backend.app.services import pipeline
    fixtures_dir = Path(__file__).resolve().parents[3] / "data" / "test_fixtures" / "startups"
    if use_fixture_startups and fixtures_dir.exists():
        pipeline.STARTUPS_DIR = fixtures_dir

    from backend.app.config import settings
    from backend.app.routers import candidates as candidates_router
    from backend.app.routers import sessions as sessions_router
    from backend.app.schemas import (
        AnswerScore,
        Claim,
        ClaimResult,
        DimensionScore,
        DomainTaggingResult,
        EvidenceRef,
        EvidenceReport,
        EvidencedProject,
        FitMatch,
        FitResult,
        GitHubProfile,
        ProjectDomainAssignment,
        ProjectDomainEvidence,
        ProjectDomainTag,
        ProjectItem,
        ProjectSummary,
        Question,
        QuestionSet,
        RepoEvidence,
        ResumeProfile,
        StartupProfile,
        TestSession,
        Verdict,
    )
    from backend.app.services import fit_scorer as real_fit_scorer, outreach_drafter
    from backend.app.services.domain_taxonomy import (
        classify_domain_relation,
        compute_in_domain_summary,
    )

    def _stub_extract(_path: Path) -> str:
        return (
            "Offline Candidate — Software Engineer\n"
            "Skills: Python, FastAPI, SQLite, Docker, GitHub\n"
            "Projects:\n"
            "EdgeSync (https://github.com/offline/edgesync) - Built durable offline telemetry queue with idempotent replay in Python and SQLite.\n"
            "QueueCraft (https://github.com/offline/queuecraft) - Implemented retry workers using Python, FastAPI, and SQLite.\n"
            "Experience: Systems Developer building distributed backend services.\n"
        )

    def _stub_parse(_text: str) -> ResumeProfile:
        return ResumeProfile(
            name="Offline Candidate",
            skills=["Python", "SQLite", "FastAPI"],
            projects=[
                ProjectItem(
                    name="EdgeSync",
                    description="Offline-first telemetry sync engine",
                    technologies=["Python", "SQLite"],
                    claims=[
                        Claim(
                            text="Implemented durable offline queue with idempotent replay",
                            type="feature",
                            source_excerpt="durable offline queue with idempotent replay",
                        )
                    ],
                    links=["https://github.com/offline/edgesync"],
                ),
                ProjectItem(
                    name="QueueCraft",
                    description="Lightweight background worker pool",
                    technologies=["Python", "FastAPI"],
                    claims=[
                        Claim(
                            text="Added exponential backoff retries for webhook delivery",
                            type="feature",
                            source_excerpt="exponential backoff retries for webhook delivery",
                        )
                    ],
                    links=["https://github.com/offline/queuecraft"],
                ),
            ],
        )

    def _stub_github(
        username: str,
        _links: list[str] | None = None,
        confirmed_emails: list[str] | None = None,
        candidate_confirmed_emails: list[str] | None = None,
    ) -> GitHubProfile:
        cand_set = {
            e.strip().lower()
            for e in (candidate_confirmed_emails or [])
            if e and e.strip()
        }
        foreign_fixtures = {
            "dev-foreign-repo": ("other-dev/hyperqueue", "other-dev", 1, 22, 23),
            "dev-foreign-share-fail": ("org-scale/hyperqueue", "org-scale", 5, 1995, 2000),
            "dev-foreign-qualify": ("team-dev/hyperqueue", "team-dev", 10, 30, 40),
        }
        if username in foreign_fixtures:
            full_name, owner, linked_cnt, other_cnt, total_cnt = foreign_fixtures[username]
            return GitHubProfile(
                username=username,
                fetched_at="2026-11-25T00:00:00Z",
                repos=[
                    RepoEvidence(
                        name="edgesync",
                        full_name=f"{username}/edgesync",
                        owner_login=username,
                        owner_matches_user=True,
                        url=f"https://github.com/{username}/edgesync",
                        languages={"Python": 12000},
                        dependencies=["fastapi", "sqlalchemy"],
                        user_commit_count=18,
                        github_linked_commit_count=18,
                        confirmed_email_commit_count=18 if confirmed_emails else 0,
                        candidate_confirmed_commit_count=0,
                        total_commit_count=18,
                        source="resume_link",
                    ),
                    RepoEvidence(
                        name="hyperqueue",
                        full_name=full_name,
                        owner_login=owner,
                        owner_matches_user=False,
                        url=f"https://github.com/{full_name}",
                        languages={"Python": 15000},
                        dependencies=["fastapi", "redis"],
                        user_commit_count=linked_cnt,
                        github_linked_commit_count=linked_cnt,
                        other_author_count=other_cnt,
                        confirmed_email_commit_count=0,
                        candidate_confirmed_commit_count=0,
                        total_commit_count=total_cnt,
                        source="resume_link",
                    ),
                ],
            )

        own_cand_commits = 5 if cand_set else 0
        return GitHubProfile(
            username=username,
            fetched_at="2026-11-25T00:00:00Z",
            repos=[
                RepoEvidence(
                    name="edgesync",
                    full_name=f"{username}/edgesync",
                    owner_login=username,
                    owner_matches_user=True,
                    url=f"https://github.com/{username}/edgesync",
                    languages={"Python": 12000},
                    dependencies=(
                        ["fastapi", "sqlalchemy", "torch"]
                        if username in ("dev-domain-tester", "dev-domain-verified")
                        else ["fastapi", "sqlalchemy"]
                    ),
                    user_commit_count=18 + own_cand_commits,
                    github_linked_commit_count=18,
                    confirmed_email_commit_count=4 if confirmed_emails else 0,
                    candidate_confirmed_commit_count=own_cand_commits,
                    total_commit_count=18 + own_cand_commits,
                    source="resume_link",
                ),
                RepoEvidence(
                    name="queuecraft",
                    full_name=f"{username}/queuecraft",
                    owner_login=username,
                    owner_matches_user=True,
                    url=f"https://github.com/{username}/queuecraft",
                    languages={"Python": 9000},
                    dependencies=["httpx"],
                    user_commit_count=12,
                    github_linked_commit_count=12,
                    total_commit_count=12,
                    source="resume_link",
                ),
            ],
        )

    def _stub_report(_resume: ResumeProfile, github: GitHubProfile) -> EvidenceReport:
        if github.username in ("dev-foreign-repo", "dev-foreign-share-fail", "dev-foreign-qualify"):
            foreign_repo = next(
                (r.full_name for r in github.repos if not r.owner_matches_user),
                "other-dev/hyperqueue",
            )
            return EvidenceReport(
                results=[
                    ClaimResult(
                        claim_text="Implemented durable offline queue with idempotent replay",
                        claim_type="feature",
                        source_section="projects",
                        project_name="EdgeSync",
                        matched_repo=f"{github.username}/edgesync",
                        verdict=Verdict.STRONG,
                        evidence=[EvidenceRef(kind="file", detail="edgesync/outbox.py:42", independent=True)],
                        checked=["edgesync/outbox.py"],
                        reason="Verified durable SQLite outbox replay logic",
                        model="offline-stub",
                    ),
                    ClaimResult(
                        claim_text="Built distributed priority scheduler in Python",
                        claim_type="feature",
                        source_section="projects",
                        project_name="HyperQueue",
                        matched_repo=foreign_repo,
                        verdict=Verdict.STRONG,
                        evidence=[EvidenceRef(kind="file", detail="hyperqueue/scheduler.py:19", independent=True)],
                        checked=["hyperqueue/scheduler.py"],
                        reason=f"Matches code in {foreign_repo}",
                        model="offline-stub",
                    ),
                ],
                projects=[
                    ProjectSummary(
                        project_name="EdgeSync",
                        repo=f"{github.username}/edgesync",
                        counts={"STRONG": 1, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 0, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                        strong_feature_claims=1,
                        strong_independent_features=1,
                        evidenced=True,
                        evidenced_reason="1 STRONG independent feature claim(s)",
                    ),
                    ProjectSummary(
                        project_name="HyperQueue",
                        repo=foreign_repo,
                        counts={"STRONG": 1, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 0, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                        strong_feature_claims=1,
                        strong_independent_features=1,
                        evidenced=True,
                        evidenced_reason="1 STRONG independent feature claim(s)",
                    ),
                ],
                evidenced_projects=[
                    EvidencedProject(project_name="EdgeSync", repo=f"{github.username}/edgesync", reason="1 STRONG independent feature claim(s)"),
                    EvidencedProject(project_name="HyperQueue", repo=foreign_repo, reason="1 STRONG independent feature claim(s)"),
                ],
                evidence_gate_passed=True,
                model="offline-stub",
                prompt_version="offline-v1",
                created_at="2026-11-25T00:00:00Z",
            )

        dispute_gate_fail_user = github.username in ("dev-dispute-pass", "dev-dispute-weak")
        if dispute_gate_fail_user:
            return EvidenceReport(
                results=[
                    ClaimResult(
                        claim_text="Implemented durable offline queue with idempotent replay",
                        claim_type="feature",
                        source_section="projects",
                        project_name="EdgeSync",
                        matched_repo=f"{github.username}/edgesync",
                        verdict=Verdict.STRONG,
                        evidence=[EvidenceRef(kind="file", detail="edgesync/outbox.py:42", independent=True)],
                        checked=["edgesync/outbox.py"],
                        reason="Verified durable SQLite outbox replay logic",
                        model="offline-stub",
                    ),
                    ClaimResult(
                        claim_text="Built replicated key-value WAL store with snapshotting",
                        claim_type="feature",
                        source_section="projects",
                        project_name="VaultLedger",
                        matched_repo=None,
                        verdict=Verdict.INSUFFICIENT_EVIDENCE,
                        evidence=[],
                        checked=[],
                        reason="no linked public repo",
                        candidate_action="link a public repo or explain in a dispute",
                        model="offline-stub",
                    ),
                ],
                projects=[
                    ProjectSummary(
                        project_name="EdgeSync",
                        repo=f"{github.username}/edgesync",
                        counts={"STRONG": 1, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 0, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                        strong_feature_claims=1,
                        strong_independent_features=1,
                        evidenced=True,
                        evidenced_reason="1 STRONG independent feature claim(s)",
                    ),
                    ProjectSummary(
                        project_name="VaultLedger",
                        repo=None,
                        counts={"STRONG": 0, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 1, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                        evidenced=False,
                        evidenced_reason="0 STRONG independent feature claims and 0/3 MODERATE feature claims",
                    ),
                ],
                evidenced_projects=[
                    EvidencedProject(project_name="EdgeSync", repo=f"{github.username}/edgesync", reason="1 STRONG independent feature claim(s)"),
                ],
                evidence_gate_passed=False,
                model="offline-stub",
                prompt_version="offline-v1",
                created_at="2026-11-25T00:00:00Z",
            )

        return EvidenceReport(
            results=[
                ClaimResult(
                    claim_text="Implemented durable offline queue with idempotent replay",
                    claim_type="feature",
                    source_section="projects",
                    project_name="EdgeSync",
                    matched_repo=f"{github.username}/edgesync",
                    verdict=Verdict.STRONG,
                    evidence=[EvidenceRef(kind="file", detail="edgesync/outbox.py:42", independent=True)],
                    checked=["edgesync/outbox.py"],
                    reason="Verified durable SQLite outbox replay logic",
                    model="offline-stub",
                ),
                ClaimResult(
                    claim_text="Added exponential backoff retries for webhook delivery",
                    claim_type="feature",
                    source_section="projects",
                    project_name="QueueCraft",
                    matched_repo=f"{github.username}/queuecraft",
                    verdict=Verdict.STRONG,
                    evidence=[EvidenceRef(kind="file", detail="queuecraft/retry.py:18", independent=True)],
                    checked=["queuecraft/retry.py"],
                    reason="Verified retry loop with jitter",
                    model="offline-stub",
                ),
                ClaimResult(
                    claim_text="Reduced tail p99 sync latency by 40%",
                    claim_type="numeric_metric",
                    source_section="projects",
                    project_name="EdgeSync",
                    matched_repo=f"{github.username}/edgesync",
                    verdict=Verdict.INSUFFICIENT_EVIDENCE,
                    evidence=[],
                    checked=["README.md"],
                    reason="Claim numbers not found verbatim in README or benchmark files",
                    model="offline-stub",
                ),
                ClaimResult(
                    claim_text="Built custom hardware telemetry aggregator",
                    claim_type="feature",
                    source_section="projects",
                    project_name="LegacyTool",
                    matched_repo=None,
                    verdict=Verdict.INSUFFICIENT_EVIDENCE,
                    evidence=[],
                    checked=[],
                    reason="no linked public repo",
                    candidate_action="link a public repo or explain in a dispute",
                    model="offline-stub",
                ),
            ],
            projects=[
                ProjectSummary(
                    project_name="EdgeSync",
                    repo=f"{github.username}/edgesync",
                    counts={"STRONG": 1, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 1, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                    strong_feature_claims=1,
                    strong_independent_features=1,
                    evidenced=True,
                    evidenced_reason="1 STRONG independent feature claim(s)",
                ),
                ProjectSummary(
                    project_name="QueueCraft",
                    repo=f"{github.username}/queuecraft",
                    counts={"STRONG": 1, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 0, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                    strong_feature_claims=1,
                    strong_independent_features=1,
                    evidenced=True,
                    evidenced_reason="1 STRONG independent feature claim(s)",
                ),
                ProjectSummary(
                    project_name="LegacyTool",
                    repo=None,
                    counts={"STRONG": 0, "MODERATE": 0, "INSUFFICIENT_EVIDENCE": 1, "UNSUPPORTED": 0, "CONTRADICTED": 0},
                    evidenced=False,
                    evidenced_reason="0 STRONG independent feature claims and 0/3 MODERATE feature claims",
                ),
            ],
            evidenced_projects=[
                EvidencedProject(project_name="EdgeSync", repo=f"{github.username}/edgesync", reason="1 STRONG independent feature claim(s)"),
                EvidencedProject(project_name="QueueCraft", repo=f"{github.username}/queuecraft", reason="1 STRONG independent feature claim(s)"),
            ],
            evidence_gate_passed=True,
            model="offline-stub",
            prompt_version="offline-v1",
            created_at="2026-11-25T00:00:00Z",
        )

    def _stub_domain_tagger(
        resume: ResumeProfile,
        github: GitHubProfile,
    ) -> DomainTaggingResult:
        repo_by_name = {r.name.lower(): r for r in github.repos}
        assignments: list[ProjectDomainAssignment] = []
        for proj in resume.projects:
            pkey = proj.name.strip().lower()
            repo = repo_by_name.get(pkey)
            matched_full = repo.full_name if repo else None
            ev_list: list[ProjectDomainEvidence] = []
            if repo is not None:
                if repo.languages:
                    first_lang = next(iter(repo.languages.keys()))
                    ev_list.append(ProjectDomainEvidence(kind="language", detail=first_lang))
                if repo.dependencies:
                    ev_list.append(ProjectDomainEvidence(kind="dependency", detail=repo.dependencies[0]))
            if not ev_list:
                ev_list = [ProjectDomainEvidence(kind="language", detail="Python")]

            if pkey == "queuecraft":
                domains = ["distributed-backend"]
            elif pkey == "hyperqueue":
                domains = ["distributed-backend"]
            else:
                domains = ["local-first-dev-infra"]

            tags = [
                ProjectDomainTag(domain=d, evidence=ev_list, source="llm-tagged")
                for d in domains
            ]
            assignments.append(
                ProjectDomainAssignment(
                    project_name=proj.name,
                    matched_repo=matched_full,
                    domains=domains,
                    tags=tags,
                    source="llm-tagged",
                    model="offline-stub",
                    prompt_version="offline-v1",
                )
            )
        return DomainTaggingResult(
            projects=assignments,
            llm_calls=1,
            model="offline-stub",
            prompt_version="offline-v1",
        )

    def _stub_fit(
        report: EvidenceReport,
        startup: StartupProfile,
        interest_domains: list[str] | None = None,
        project_domains: dict[str, list[str]] | None = None,
    ) -> FitResult:
        weights_map = real_fit_scorer.compute_project_domain_weights(
            report,
            interest_domains,
            project_domains,
        )
        raw_matches: list[FitMatch] = []
        base_domain_fit = 0.1
        base_skill_fit = 0.05
        base_overall = 0.0775
        weak = True
        gaps = [f"{p.id}: {p.title}" for p in startup.hard_problems] or ["Limited domain overlap in offline stub"]

        if startup.slug == "verifield":
            prob_id = startup.hard_problems[0].id if startup.hard_problems else "vf-domain-drift"
            dinfo = weights_map.get("edgesync")
            proj_w = float(dinfo["weight"]) if dinfo is not None else 1.0
            raw_matches = [
                FitMatch(
                    project_name="EdgeSync",
                    matched_repo=f"{report.projects[0].repo if report.projects else 'offline/edgesync'}",
                    startup_problem_id=prob_id,
                    tech_overlap=["Python", "SQLite"],
                    tech_overlap_sources={"Python": "language", "SQLite": "dependency"},
                    relation="direct",
                    evidence_refs=[EvidenceRef(kind="file", detail="edgesync/outbox.py:42")],
                    explanation="Direct offline synchronization and SQLite durability match",
                    project_domains=list(dinfo["domains"]) if dinfo else [],
                    project_domain_relation=dinfo["relation"] if dinfo else None,
                    project_domain_weight=dinfo["weight"] if dinfo else None,
                )
            ]
            base_domain_fit = round(0.82 * proj_w, 4)
            base_skill_fit = round(0.79 * proj_w, 4)
            base_overall = round(0.8065 * proj_w, 4)
            weak = False
            gaps = []
        elif startup.slug == "hyperbase":
            hb_prob1 = startup.hard_problems[0].id if startup.hard_problems else "hb-offline-merge"
            hb_prob2 = startup.hard_problems[1].id if len(startup.hard_problems) > 1 else hb_prob1
            ed_info = weights_map.get("edgesync")
            qc_info = weights_map.get("queuecraft")
            ed_w = float(ed_info["weight"]) if ed_info is not None else 1.0
            qc_w = float(qc_info["weight"]) if qc_info is not None else 1.0
            raw_matches = [
                FitMatch(
                    project_name="EdgeSync",
                    matched_repo="offline/edgesync",
                    startup_problem_id=hb_prob1,
                    tech_overlap=["Python", "SQLite"],
                    tech_overlap_sources={"Python": "language", "SQLite": "dependency"},
                    relation="direct",
                    evidence_refs=[EvidenceRef(kind="file", detail="edgesync/outbox.py:42")],
                    explanation="Direct SQLite offline sync outbox replay match",
                    project_domains=list(ed_info["domains"]) if ed_info else [],
                    project_domain_relation=ed_info["relation"] if ed_info else None,
                    project_domain_weight=ed_info["weight"] if ed_info else None,
                ),
                FitMatch(
                    project_name="QueueCraft",
                    matched_repo="offline/queuecraft",
                    startup_problem_id=hb_prob2,
                    tech_overlap=["Python"],
                    tech_overlap_sources={"Python": "language"},
                    relation="adjacent",
                    evidence_refs=[EvidenceRef(kind="file", detail="queuecraft/retry.py:18")],
                    explanation="Adjacent worker retry queuing patterns apply to burst ingestion",
                    project_domains=list(qc_info["domains"]) if qc_info else [],
                    project_domain_relation=qc_info["relation"] if qc_info else None,
                    project_domain_weight=qc_info["weight"] if qc_info else None,
                ),
            ]
            avg_w = (ed_w + 0.6 * qc_w) / 1.6
            base_domain_fit = round(min(1.0, 0.85 * avg_w), 4)
            base_skill_fit = round(min(1.0, 0.80 * avg_w), 4)
            base_overall = round(min(1.0, 0.8275 * avg_w), 4)
            weak = False
            gaps = []

        fit = FitResult(
            startup_slug=startup.slug,
            domain_fit=base_domain_fit,
            skill_fit=base_skill_fit,
            overall=base_overall,
            project_domain_weights={v["project_name"]: v for v in weights_map.values()},
            weak_match=weak,
            matches=raw_matches,
            gaps=gaps,
            llm_calls=1,
            model="offline-stub",
            prompt_version="offline-v1",
        )
        return real_fit_scorer.apply_startup_interest_ranking(fit, startup, interest_domains)

    _qgen_counter = {"n": 0}

    def _stub_questions(
        fit: FitResult,
        startup: StartupProfile,
        report: EvidenceReport | None = None,
        github: GitHubProfile | None = None,
        interest_domains: list[str] | None = None,
        project_domains: dict[str, list[str]] | None = None,
        **_kwargs,
    ) -> QuestionSet:
        selected = [d for d in (interest_domains or []) if d]
        proj_tags = {k.strip().lower(): list(v) for k, v in (project_domains or {}).items()}
        dom_summary = (
            compute_in_domain_summary(report, project_domains, selected, target_domain=startup.domain)
            if selected
            else None
        )
        in_dom_count = dom_summary["in_domain_verified_projects"] if dom_summary else None
        dom_msg = dom_summary["message"] if dom_summary else None
        closest = (
            list(dom_summary["closest_verified_work"])
            if dom_summary and dom_summary["closest_verified_work"]
            else ["EdgeSync", "QueueCraft"]
        )

        if fit.weak_match or startup.slug == "voltcore":
            reason = "No direct or adjacent verified project overlap"
            if in_dom_count == 0 and dom_msg:
                reason = f"{dom_msg} {reason}"
            return QuestionSet(
                startup_slug=startup.slug,
                questions=[],
                weak_match=True,
                reason=reason,
                closest_verified_work=closest,
                in_domain_verified_projects=in_dom_count,
                domain_message=dom_msg,
                in_domain_pairs=0,
                transferable_pairs=0,
                model="offline-stub",
                verifier_model="offline-stub",
                prompt_version="offline-v1",
            )

        _qgen_counter["n"] += 1
        attempt_tag = f" [attempt-{_qgen_counter['n']}]" if _qgen_counter["n"] > 1 else ""
        prob_id = startup.hard_problems[0].id if startup.hard_problems else "offline-sync"

        candidates_raw = [
            (
                "EdgeSync",
                f"In EdgeSync, how do you prevent duplicate mutations when a client reconnects after a partial batch timeout?{attempt_tag}",
                EvidenceRef(kind="file", detail="edgesync/outbox.py:42"),
                "Grounded in outbox sequence handling",
            ),
            (
                "QueueCraft",
                f"In QueueCraft, what failure modes drove your retry backoff ceiling and jitter choices?{attempt_tag}",
                EvidenceRef(kind="file", detail="queuecraft/retry.py:18"),
                "Grounded in retry loop design",
            ),
        ]

        def _is_in_dom(pname: str) -> bool:
            tags = proj_tags.get(pname.strip().lower(), [])
            if selected:
                return classify_domain_relation(tags, selected) == "in_domain"
            if tags:
                return classify_domain_relation(tags, [startup.domain]) == "in_domain"
            return True

        ordered_cands = sorted(
            enumerate(candidates_raw),
            key=lambda item: (0 if _is_in_dom(item[1][0]) else 1, item[0]),
        )
        in_dom_pairs = sum(1 for _, c in ordered_cands if _is_in_dom(c[0]))
        transfer_pairs = len(ordered_cands) - in_dom_pairs

        questions_out: list[Question] = []
        for idx, (_, (pname, qtext, gref, vreason)) in enumerate(ordered_cands, start=1):
            is_dom = _is_in_dom(pname)
            final_text = qtext if is_dom else f"[Transferable angle] {qtext}"
            questions_out.append(
                Question(
                    id=f"q{idx}",
                    text=final_text,
                    project_name=pname,
                    grounded_in=[gref],
                    startup_problem_id=prob_id,
                    context_chars=400,
                    verification_verdict="YES",
                    verification_reason=vreason,
                )
            )

        return QuestionSet(
            startup_slug=startup.slug,
            questions=questions_out,
            weak_match=False,
            reason=dom_msg if in_dom_count == 0 else None,
            closest_verified_work=closest if in_dom_count == 0 else [],
            in_domain_verified_projects=in_dom_count,
            domain_message=dom_msg,
            in_domain_pairs=in_dom_pairs,
            transferable_pairs=transfer_pairs,
            candidates_generated=4,
            questions_verified=len(questions_out),
            model="offline-stub",
            verifier_model="offline-stub",
            prompt_version="offline-v1",
        )

    def _stub_followup(question: Question, _answer: str) -> str:
        return f"How would your design in {question.project_name} handle storage corruption mid-sync?"

    def _stub_evaluate(
        startup_slug: str,
        questions: list[Question],
        answers: dict[str, str],
        followup_answers: dict[str, str],
        followups: dict[str, str],
        seconds_per_question: dict[str, float],
        used_dispute: bool = False,
    ) -> TestSession:
        threshold = settings.min_test_score_with_dispute if used_dispute else settings.min_test_score
        scores = []
        for q in questions:
            ans_text = (answers.get(q.id) or "").strip()
            quote_phrase = ans_text[:48] if ans_text else "idempotent"
            scores.append(
                AnswerScore(
                    question_id=q.id,
                    dimensions=[
                        DimensionScore(dimension="specificity_to_own_design", score=3, reason="Specific implementation detail", quotes=[quote_phrase]),
                        DimensionScore(dimension="tradeoff_reasoning", score=3, reason="Clear durability vs latency tradeoff", quotes=[quote_phrase]),
                        DimensionScore(dimension="technical_correctness", score=3, reason="Sound mechanism", quotes=[quote_phrase]),
                        DimensionScore(dimension="problem_understanding", score=2, reason="Solid edge-case handling", quotes=[quote_phrase]),
                    ],
                    score=0.90,
                    followup_score=0.86 if q.id in followup_answers else 0.0,
                    combined_score=0.888 if q.id in followup_answers else 0.90,
                )
            )
        answered = [s.combined_score or s.score for s in scores if s.question_id in answers]
        total = round(sum(answered) / len(scores), 4) if scores and answered else 0.0
        return TestSession(
            startup_slug=startup_slug,
            questions=questions,
            answers=answers,
            followups=followups,
            followup_answers=followup_answers,
            scores=scores,
            total=total,
            passed=total >= threshold and len(answered) == len(questions),
            used_dispute=used_dispute,
            seconds_per_question=seconds_per_question,
            model="offline-stub",
            prompt_version="offline-v1",
        )

    def _stub_dispute_question(
        project_name: str,
        category: str,
        claim_texts: list[str],
        explanation: str,
        previous_questions: list[str] | None = None,
    ) -> str:
        attempt = len(previous_questions or []) + 1
        if category == "DIFFERENT_ACCOUNT":
            return f"[q#{attempt}] In {project_name}, how did you structure integration boundaries and failure retries across components?"
        return f"[q#{attempt}] In {project_name}, what failure modes and latency vs durability trade-offs shaped your storage or sync architecture?"

    def _stub_dispute_score(
        dispute_id: str,
        project_name: str,
        category: str,
        claim_texts: list[str],
        explanation: str,
        question_text: str,
        answer_text: str,
    ) -> tuple[AnswerScore, bool]:
        weak = "WEAK_GENERIC_ANSWER" in answer_text or len(answer_text.strip()) < 90
        if weak:
            scored = AnswerScore(
                question_id=f"dispute-{dispute_id[:8]}",
                dimensions=[
                    DimensionScore(dimension="specificity_to_own_design", score=0, reason="Generic overview lacking concrete mechanisms", quotes=[]),
                    DimensionScore(dimension="tradeoff_reasoning", score=1, reason="Vague mention without constraints", quotes=[answer_text[:20]]),
                    DimensionScore(dimension="technical_correctness", score=1, reason="Broadly true textbook statement", quotes=[answer_text[:20]]),
                    DimensionScore(dimension="problem_understanding", score=1, reason="Minimal failure-mode detail", quotes=[answer_text[:20]]),
                ],
                generic_flags=["textbook_definition", "no_concrete_tradeoff"],
                score=0.25,
            )
            return scored, False
        scored = AnswerScore(
            question_id=f"dispute-{dispute_id[:8]}",
            dimensions=[
                DimensionScore(dimension="specificity_to_own_design", score=3, reason="Concrete write-ahead log and retry mechanism", quotes=[answer_text[:20]]),
                DimensionScore(dimension="tradeoff_reasoning", score=3, reason="Clear durability vs throughput trade-off", quotes=[answer_text[:20]]),
                DimensionScore(dimension="technical_correctness", score=2, reason="Technically sound failure handling", quotes=[answer_text[:20]]),
                DimensionScore(dimension="problem_understanding", score=2, reason="Addresses partial writes and recovery", quotes=[answer_text[:20]]),
            ],
            score=0.8333,
        )
        return scored, True

    def _stub_outreach_call_llm(
        prompt: str | list[dict[str, str]],
        system: str | None = None,
        max_tokens: int = 16384,
        temperature: float | None = None,
        model: str | None = None,
        response_mime_type: str | None = None,
        response_schema=None,
    ) -> str:
        import json
        import re

        prompt_text = prompt if isinstance(prompt, str) else "\n".join(m.get("content", "") for m in prompt)
        sname_m = re.search(r"- Startup:\s*(.+?)\s+\(([^)]+)\)", prompt_text)
        startup_name = sname_m.group(1).strip() if sname_m else "VeriField"
        hp_m = re.search(r"- Hard problems:\s*\n-\s*([^:\n]+):\s*([^\n—]+)", prompt_text)
        hp_id = hp_m.group(1).strip() if hp_m else "vf-mobile-latency"
        hp_title = hp_m.group(2).strip() if hp_m else "target problem"

        if "DEV_DRAFT_LONG_TRIGGER" in prompt_text or "dev-draft-long/" in prompt_text:
            long_body = (
                "In EdgeSync (edgesync/outbox.py:42), we implemented a durable SQLite outbox queue with "
                "deterministic sequence numbers and idempotent replay so interrupted mobile batches recover cleanly "
                "without duplicate server writes. Addressing "
                + hp_title
                + " requires careful memory and batch budgeting under constraint so background queue persistence "
                "never starves primary request handling during poor connectivity intervals. Beyond basic queueing, "
                "our checkpoint persistence design separates write-ahead batching, retry scheduling with bounded jitter, "
                "and strict sequence ordering to preserve predictable latency guarantees even when local storage "
                "throughput degrades under load. Happy to share deeper design benchmarks and engineering answers at "
                "[Proof Card link] whenever helpful for your roadmap and upcoming technical evaluation cycle this week."
            )
            return json.dumps(
                {
                    "subject": f"EdgeSync outbox replay + {startup_name}",
                    "draft": long_body,
                    "cited_facts": ["edgesync/outbox.py:42"],
                    "hard_problem_id": hp_id,
                }
            )

        if "DEV_DRAFT_UNVERIFIED_TRIGGER" in prompt_text or "dev-draft-unverified/" in prompt_text:
            return json.dumps(
                {
                    "subject": f"EdgeSync performance + {startup_name}",
                    "draft": (
                        f"In EdgeSync (edgesync/outbox.py:42), I also reduced tail p99 sync latency by 40% and built LegacyTool. "
                        f"For {startup_name}'s {hp_title}, bounded queue flushing prevents stalls. Notes: [Proof Card link]"
                    ),
                    "cited_facts": ["edgesync/outbox.py:42"],
                    "hard_problem_id": hp_id,
                }
            )

        valid_draft = (
            f"In EdgeSync (edgesync/outbox.py:42), we built an idempotent SQLite outbox queue using sequence "
            f"checkpoints for safe reconnect replay. For {startup_name}'s {hp_title}, capping local flush batches "
            f"prevents background sync stalls on constrained devices. Full technical verification and answers: [Proof Card link]"
        )
        return json.dumps(
            {
                "subject": f"EdgeSync outbox replay + {startup_name}",
                "draft": valid_draft,
                "cited_facts": [
                    "edgesync/outbox.py:42",
                    "Implemented durable offline queue with idempotent replay",
                ],
                "hard_problem_id": hp_id,
            }
        )

    def _offline_run_analysis(candidate_id: str, pdf_bytes: bytes) -> None:
        pipeline.run_analysis(candidate_id, pdf_bytes, session_factory=pipeline.SessionLocal, use_stage_cache=False)

    candidates_router.run_analysis = _offline_run_analysis
    candidates_router.generate_dispute_question = _stub_dispute_question
    candidates_router.score_dispute_answer = _stub_dispute_score
    outreach_drafter.call_llm = _stub_outreach_call_llm
    pipeline.extract_text = _stub_extract
    pipeline._extract_from_bytes = lambda _bytes: _stub_extract(Path("."))
    pipeline.parse_resume = _stub_parse
    pipeline.analyze_github = _stub_github
    pipeline.check_resume = _stub_report
    pipeline.tag_project_domains = _stub_domain_tagger
    pipeline.score_fit = _stub_fit
    sessions_router.generate_questions = _stub_questions
    sessions_router.generate_followup = _stub_followup
    sessions_router.evaluate_session = _stub_evaluate
