"""Deterministic shortlist pre-filter & scale tests (6, 40, and 200 startups)."""

from contextlib import contextmanager
import io
import json
from pathlib import Path
import sys
import tempfile
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.config import settings
from backend.app.database import Base, get_db
from backend.app.models import FitResultRecord
from backend.app.schemas import (
    ClaimResult,
    EvidenceRef,
    EvidenceReport,
    FounderContact,
    HardProblem,
    StartupProfile,
    Verdict,
)
from backend.app.services.domain_taxonomy import load_domains
from backend.app.services.shortlist import shortlist_startups

DOMAIN_STACKS: dict[str, list[str]] = {
    "distributed-backend": ["Python", "FastAPI", "Redis", "PostgreSQL", "Kafka"],
    "local-first-dev-infra": ["Python", "SQLite", "TypeScript", "CRDT", "WebSockets"],
    "fintech-saas": ["Python", "Django", "PostgreSQL", "Stripe", "Redis"],
    "ml-infrastructure": ["Python", "PyTorch", "CUDA", "Triton", "Ray"],
    "applied-ml-vision": ["Python", "PyTorch", "OpenCV", "ONNX Runtime", "Ultralytics"],
    "embedded-firmware": ["C", "C++", "FreeRTOS", "PlatformIO", "UART"],
    "web-apps-frontend": ["TypeScript", "React", "Next.js", "CSS", "GraphQL"],
    "data-engineering": ["Python", "DuckDB", "dbt", "Apache Arrow", "PostgreSQL"],
    "security-identity": ["Go", "Rust", "OAuth2", "OIDC", "TLS"],
    "cloud-devops": ["Go", "Kubernetes", "Terraform", "Docker", "Prometheus"],
}


def _make_startup(slug: str, name: str, domain: str, tech_stack: list[str]) -> StartupProfile:
    return StartupProfile(
        slug=slug,
        name=name,
        one_liner=f"{name} builds production {domain} infrastructure.",
        domain=domain,
        tech_stack=tech_stack,
        hard_problems=[
            HardProblem(
                id=f"{slug}-hp-1",
                title=f"Scale {name} execution path",
                description=f"Reduce tail latency across {tech_stack[0]} pipelines under failure.",
            )
        ],
        founder=FounderContact(
            name=f"Founder {name}",
            role="CTO",
            email=f"founder+{slug}@example.com",
            x_handle=f"@{slug}_founder",
        ),
    )


def _generate_dummy_catalog(target_dir: Path, count: int) -> list[StartupProfile]:
    target_dir.mkdir(parents=True, exist_ok=True)
    for existing in target_dir.glob("*.json"):
        existing.unlink()

    domains = [d["slug"] for d in load_domains()]
    profiles: list[StartupProfile] = []
    for i in range(count):
        if i == 0:
            slug = "verifield"
            dom = "distributed-backend"
            stack = ["Python", "FastAPI", "Redis", "SQLite"]
        elif i == 1:
            slug = "hyperbase"
            dom = "local-first-dev-infra"
            stack = ["Python", "SQLite", "FastAPI", "WebSockets"]
        elif i == 2 and count >= 3:
            slug = "voltcore"
            dom = "embedded-firmware"
            stack = ["C", "C++", "FreeRTOS", "PlatformIO"]
        else:
            dom = domains[i % len(domains)]
            slug = f"dummy-{dom[:10]}-{i:03d}"
            base_stack = list(DOMAIN_STACKS.get(dom, ["Python", "PostgreSQL"]))
            if i % 4 == 0 and "SQLite" not in base_stack:
                base_stack.append("SQLite")
            if i % 5 == 0 and "FastAPI" not in base_stack:
                base_stack.append("FastAPI")
            stack = base_stack

        sp = _make_startup(slug, f"Dummy Startup {i:03d}", dom, stack)
        (target_dir / f"{slug}.json").write_text(
            json.dumps(sp.model_dump(), indent=2),
            encoding="utf-8",
        )
        profiles.append(sp)
    return profiles


def _test_unit_shortlist_rules() -> None:
    from backend.app.services import llm_client

    orig_call_llm = llm_client.call_llm

    def _forbid_llm(*_args, **_kwargs):
        raise AssertionError("shortlist_startups must never call any LLM")

    llm_client.call_llm = _forbid_llm
    try:
        report = EvidenceReport(
            results=[
                ClaimResult(
                    claim_text="Built FastAPI service backed by SQLite queue",
                    claim_type="feature",
                    source_section="projects",
                    project_name="EdgeSync",
                    verdict=Verdict.STRONG,
                    reason="Verified FastAPI + SQLite + Python",
                    evidence=[
                        EvidenceRef(kind="dependency", detail="fastapi"),
                        EvidenceRef(kind="dependency", detail="sqlite"),
                        EvidenceRef(kind="language", detail="Python"),
                    ],
                ),
                ClaimResult(
                    claim_text="Unverified Go microservice claim",
                    claim_type="feature",
                    source_section="projects",
                    project_name="UnverifiedApp",
                    verdict=Verdict.INSUFFICIENT_EVIDENCE,
                    reason="Missing evidence",
                    evidence=[
                        EvidenceRef(kind="dependency", detail="kafka"),
                        EvidenceRef(kind="language", detail="Go"),
                    ],
                ),
            ],
            projects=[],
            evidenced_projects=[],
            evidence_gate_passed=True,
            model="unit-test",
            prompt_version="unit-v1",
            created_at="2026-11-26T00:00:00Z",
        )

        # 1. Domain match > adjacent > other, and dependency weight > language weight.
        s_in = _make_startup("s-in", "In Domain Dep", "distributed-backend", ["FastAPI", "Redis"])
        s_adj = _make_startup("s-adj", "Adjacent Dep", "local-first-dev-infra", ["FastAPI", "Redis"])
        s_other_dep = _make_startup("s-other-dep", "Other Dep", "embedded-firmware", ["FastAPI", "C"])
        s_other_lang = _make_startup("s-other-lang", "Other Lang", "embedded-firmware", ["Python", "C"])
        s_unverified = _make_startup("s-unver", "Unverified Kafka", "embedded-firmware", ["Kafka", "Go"])

        ranked = shortlist_startups(
            candidate_interests=["distributed-backend"],
            verified_claims=report,
            startups=[s_unverified, s_other_lang, s_other_dep, s_adj, s_in],
            n=5,
        )
        slugs = [r["startup_slug"] for r in ranked]
        assert slugs == ["s-in", "s-adj", "s-other-dep", "s-other-lang", "s-unver"], f"Unexpected order: {slugs}"
        assert ranked[2]["tech_score"] > ranked[3]["tech_score"], "Expected dependency weight > language weight"
        assert ranked[4]["matched_dependencies"] == [] and ranked[4]["matched_languages"] == [], (
            "INSUFFICIENT claim technologies must not match"
        )
        assert all(r["reasons"] and isinstance(r["reason"], str) for r in ranked), "Missing reasons"

        # 2. Diversity rule: >= 3 startups outside interests even if >= 12 in-interest startups match.
        catalog: list[StartupProfile] = []
        for i in range(15):
            catalog.append(
                _make_startup(
                    f"in-dom-{i:02d}",
                    f"In Domain {i}",
                    "distributed-backend",
                    ["FastAPI", "SQLite"],
                )
            )
        for i in range(5):
            catalog.append(
                _make_startup(
                    f"out-dom-{i:02d}",
                    f"Outside Domain {i}",
                    "embedded-firmware",
                    ["C", "FreeRTOS"],
                )
            )

        top12 = shortlist_startups(["distributed-backend"], report, catalog, n=12)
        assert len(top12) == 12
        outside_cnt = sum(1 for item in top12 if not item["in_interests"])
        assert outside_cnt >= 3, f"Expected >= 3 outside-interest startups, got {outside_cnt}"
        assert len({item["startup_slug"] for item in top12}) == 12

        # 3. Bad case: candidate has NO interests selected
        empty_int_res = shortlist_startups([], report, catalog, n=12)
        assert len(empty_int_res) == 12
        assert all("no interests selected" in item["reason"] for item in empty_int_res)
        assert empty_int_res[0]["matched_dependencies"], "Expected tech overlap still ranks first without interests"

        # 4. Bad case: selected interests have zero matching startups + transferable-only language skills
        lang_only_report = EvidenceReport(
            results=[
                ClaimResult(
                    claim_text="Built UI helper in TypeScript",
                    claim_type="feature",
                    source_section="projects",
                    project_name="UiHelper",
                    verdict=Verdict.MODERATE,
                    reason="Verified language only",
                    evidence=[EvidenceRef(kind="language", detail="Elixir")],
                )
            ],
            projects=[],
            evidenced_projects=[],
            evidence_gate_passed=False,
            model="unit-test",
            prompt_version="unit-v1",
            created_at="2026-11-26T00:00:00Z",
        )
        no_match_res = shortlist_startups(["security-identity"], lang_only_report, catalog, n=12)
        assert len(no_match_res) == 12, "List must not be empty when selected interests have 0 matching startups"
        assert sum(1 for x in no_match_res if not x["in_interests"]) == 12
        assert all(
            ("Outside selected interests" in x["reason"] or "Adjacent domain" in x["reason"])
            and "No verified dependency or language overlap" in x["reason"]
            for x in no_match_res
        )

        # 5. 'other' domain: zero domain boost even with non-zero other weight, cannot boost as interest,
        # ranks behind supported domains on tie, and keeps honest 'Outside the supported domains' label.
        s_cls = _make_startup("s-cls", "Classified Co", "embedded-firmware", ["C"])
        s_uncls = _make_startup("s-uncls", "Unclassified Co", "other", ["C"])
        orig_other_w = settings.shortlist_other_domain_weight
        settings.shortlist_other_domain_weight = 0.25
        try:
            mixed = shortlist_startups(["other", "distributed-backend"], report, [s_uncls, s_cls], n=2)
        finally:
            settings.shortlist_other_domain_weight = orig_other_w
        assert [m["startup_slug"] for m in mixed] == ["s-cls", "s-uncls"], mixed
        assert mixed[1]["domain_score"] == 0.0 and mixed[1]["in_interests"] is False
        assert "Outside the supported domains" in mixed[1]["reason"], mixed[1]

        # 6. Empty interests + 'other' startup must not break and still ranks classified domains first on tie
        mixed_empty = shortlist_startups([], report, [s_uncls, s_cls], n=2)
        assert [m["startup_slug"] for m in mixed_empty] == ["s-cls", "s-uncls"], mixed_empty
        assert mixed_empty[1]["domain_score"] == 0.0
        assert "Outside the supported domains" in mixed_empty[1]["reason"], mixed_empty[1]

        # 7. Legacy DB project tag containing 'other' handled safely in compute_in_domain_summary
        from backend.app.services.domain_taxonomy import compute_in_domain_summary
        legacy_sum = compute_in_domain_summary(
            report=None,
            project_domains={"OldProject": ["other"]},
            selected_domains=["distributed-backend", "other"],
        )
        assert legacy_sum["selected_domains"] == ["distributed-backend"], legacy_sum

        print(
            f"[UNIT] shortlist_startups passed: {outside_cnt}/12 outside-interest diversity preserved, "
            "deps > langs, empty-interests, zero-match fallback, and 'other' zero-boost verified."
        )
    finally:
        llm_client.call_llm = orig_call_llm


def _test_on_demand_quota_cap() -> None:
    total_startups = 40
    with _isolated_offline_env(total_startups) as env:
        client: TestClient = env["client"]
        fit_counter: dict[str, int] = env["fit_counter"]

        r_login = client.get("/auth/dev-login?user=quota-tester")
        assert r_login.status_code == 200
        cid = r_login.json()["candidate"]["id"]
        assert client.post("/candidates", json={"processing_notice_accepted": True, "data_consent": False}).status_code == 201

        # 'other' must never be exposed in /domains or selectable as an interest
        dom_slugs = [d["slug"] for d in client.get("/domains").json()["domains"]]
        assert "other" not in dom_slugs, dom_slugs
        assert client.put(
            f"/candidates/{cid}/interests",
            json={"interest_domains": ["other"]},
        ).status_code == 422
        assert client.post(
            f"/candidates/{cid}/analyze",
            files={"file": ("resume.pdf", b"%PDF-1.4\nOffline Resume\n", "application/pdf")},
        ).status_code in (200, 202)

        st_data = client.get(f"/candidates/{cid}/startups").json()
        unscored = [x["startup_slug"] for x in st_data["startups"] if not x["scored"]]
        assert len(unscored) >= settings.max_on_demand_fit_per_day + 1

        fit_counter["calls"] = 0
        for idx in range(settings.max_on_demand_fit_per_day):
            slug = unscored[idx]
            r_sc = client.post(f"/candidates/{cid}/startups/{slug}/score")
            assert r_sc.status_code == 200, f"Unexpected failure at on-demand #{idx + 1}: {r_sc.text}"
        assert fit_counter["calls"] == settings.max_on_demand_fit_per_day

        # Re-opening cached startups does NOT hit daily cap and runs 0 extra score_fit calls
        r_rep = client.get(f"/candidates/{cid}/startups/{unscored[0]}")
        assert r_rep.status_code == 200 and r_rep.json()["cache_hit"] is True
        assert fit_counter["calls"] == settings.max_on_demand_fit_per_day

        # Next uncached startup hits 429 daily cap via both POST .../score and GET .../startups/{slug}
        blocked_slug = unscored[settings.max_on_demand_fit_per_day]
        r_over1 = client.post(f"/candidates/{cid}/startups/{blocked_slug}/score")
        assert r_over1.status_code == 429, f"Expected 429 over daily on-demand cap, got {r_over1.status_code}: {r_over1.text}"
        r_over2 = client.get(f"/candidates/{cid}/startups/{blocked_slug}")
        assert r_over2.status_code == 429
        assert fit_counter["calls"] == settings.max_on_demand_fit_per_day
        print(f"[QUOTA] Daily on-demand cap ({settings.max_on_demand_fit_per_day}/24h) enforced cleanly with 429 and free cache hits.")


@contextmanager
def _isolated_offline_env(startups_count: int):
    import backend.app.database as db_mod
    import backend.app.routers.candidates as candidates_router
    import backend.app.routers.sessions as sessions_router
    from backend.app.main import app
    from backend.app.services import llm_client, offline_stubs, pipeline

    offline_stubs.install_offline_stubs()

    with tempfile.TemporaryDirectory(prefix=f"knock_shortlist_{startups_count}_") as tmp:
        tmp_path = Path(tmp)
        db_file = tmp_path / "test.db"
        cache_root = tmp_path / ".cache" / "candidates"
        startups_dir = tmp_path / "startups"
        cache_root.mkdir(parents=True, exist_ok=True)
        _generate_dummy_catalog(startups_dir, startups_count)

        engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
        from sqlalchemy import event

        @event.listens_for(engine, "connect")
        def _set_fk_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(bind=engine)
        TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

        def override_get_db():
            db = TestingSessionLocal()
            try:
                yield db
            finally:
                db.close()

        saved_vals = (
            db_mod.SessionLocal,
            db_mod.engine,
            pipeline.SessionLocal,
            pipeline.STARTUPS_DIR,
            pipeline.CACHE_DIR,
            pipeline.CANDIDATES_CACHE_DIR,
            llm_client.CACHE_ROOT_DIR,
            llm_client.LLM_CACHE_DIR,
            app.dependency_overrides.get(get_db),
            pipeline.score_fit,
        )

        fit_counter = {"calls": 0}
        stubbed_score_fit = pipeline.score_fit

        def counted_score_fit(*args, **kwargs):
            fit_counter["calls"] += 1
            return stubbed_score_fit(*args, **kwargs)

        db_mod.SessionLocal = TestingSessionLocal
        db_mod.engine = engine
        pipeline.SessionLocal = TestingSessionLocal
        pipeline.STARTUPS_DIR = startups_dir
        pipeline.CACHE_DIR = tmp_path / ".cache"
        pipeline.CANDIDATES_CACHE_DIR = cache_root
        llm_client.CACHE_ROOT_DIR = tmp_path / ".cache"
        llm_client.LLM_CACHE_DIR = tmp_path / ".cache" / "llm"
        app.dependency_overrides[get_db] = override_get_db
        pipeline.score_fit = counted_score_fit

        try:
            with TestClient(app) as client:
                yield {
                    "client": client,
                    "fit_counter": fit_counter,
                    "cache_root": cache_root,
                    "SessionLocal": TestingSessionLocal,
                }
        finally:
            (
                db_mod.SessionLocal,
                db_mod.engine,
                pipeline.SessionLocal,
                pipeline.STARTUPS_DIR,
                pipeline.CACHE_DIR,
                pipeline.CANDIDATES_CACHE_DIR,
                llm_client.CACHE_ROOT_DIR,
                llm_client.LLM_CACHE_DIR,
                prev_override,
                pipeline.score_fit,
            ) = saved_vals
            if prev_override is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = prev_override
            engine.dispose()


def _assert_no_founder_leak(payload: object, label: str) -> None:
    txt = str(payload)
    assert "@example.com" not in txt and "x_handle" not in txt, f"Founder leak in {label}"


def _run_scale_scenario(total_startups: int) -> None:
    from backend.app.main import app  # noqa: F401
    expected_shortlist = min(total_startups, settings.fit_shortlist_limit)

    with _isolated_offline_env(total_startups) as env:
        client: TestClient = env["client"]
        fit_counter: dict[str, int] = env["fit_counter"]
        cache_root: Path = env["cache_root"]
        SessionLocal = env["SessionLocal"]

        r_login = client.get(f"/auth/dev-login?user=shortlist-test-{total_startups}")
        assert r_login.status_code == 200, r_login.text
        cid = r_login.json()["candidate"]["id"]

        r_consent = client.post(
            "/candidates",
            json={"processing_notice_accepted": True, "data_consent": False},
        )
        assert r_consent.status_code == 201, r_consent.text

        r_int = client.put(
            f"/candidates/{cid}/interests",
            json={"interest_domains": ["distributed-backend", "local-first-dev-infra"]},
        )
        assert r_int.status_code == 200, r_int.text

        fit_counter["calls"] = 0
        stdout_buf = io.StringIO()
        prev_stdout = sys.stdout
        try:
            sys.stdout = stdout_buf
            r_up = client.post(
                f"/candidates/{cid}/analyze",
                files={"file": ("resume.pdf", b"%PDF-1.4\nOffline Resume\n", "application/pdf")},
            )
        finally:
            sys.stdout = prev_stdout
        printed_output = stdout_buf.getvalue()
        assert r_up.status_code in (200, 202), r_up.text

        upload_lines = [line for line in printed_output.splitlines() if "[Upload LLM Calls]" in line]
        assert upload_lines, f"Expected [Upload LLM Calls] output for {total_startups} startups"
        print(f"[SCALE={total_startups}] {upload_lines[-1]}")
        assert fit_counter["calls"] == expected_shortlist, (
            f"Expected {expected_shortlist} fit LLM calls during upload, got {fit_counter['calls']}"
        )

        r_ana = client.get(f"/candidates/{cid}/analysis")
        assert r_ana.status_code == 200
        ana = r_ana.json()
        summary = ana.get("llm_calls_summary") or {}
        assert summary.get("total_startups") == total_startups, summary
        assert summary.get("shortlisted_startups") == expected_shortlist, summary
        assert summary.get("fit") == expected_shortlist, summary

        r_st = client.get(f"/candidates/{cid}/startups")
        assert r_st.status_code == 200
        st_data = r_st.json()
        _assert_no_founder_leak(st_data, f"GET /startups scale={total_startups}")
        assert st_data["total_startups"] == total_startups
        assert st_data["scored_count"] == expected_shortlist
        assert st_data["not_scored_count"] == total_startups - expected_shortlist

        items = st_data["startups"]
        scored_items = [x for x in items if x["scored"] is True]
        unscored_items = [x for x in items if x["scored"] is False]
        assert len(scored_items) == expected_shortlist
        assert len(unscored_items) == total_startups - expected_shortlist
        assert all(x["fit_status"] == "scored" and x["overall"] is not None for x in scored_items)
        assert all(
            x["fit_status"] == "not_scored_yet"
            and x["overall"] is None
            and len(x["shortlist_reasons"]) >= 1
            and x["shortlist_score"] is not None
            for x in unscored_items
        )

        if total_startups >= 12:
            outside_scored = sum(1 for x in scored_items if not x.get("interest_match"))
            assert outside_scored >= 3, f"Expected >= 3 outside-interest startups scored, got {outside_scored}"

        # rescore_candidate_fit (via PUT /interests) must also run only shortlist count
        fit_counter["calls"] = 0
        r_rescore = client.put(
            f"/candidates/{cid}/interests",
            json={"interest_domains": ["applied-ml-vision"]},
        )
        assert r_rescore.status_code == 200, r_rescore.text
        assert fit_counter["calls"] == expected_shortlist, (
            f"Expected {expected_shortlist} fit calls during rescore, got {fit_counter['calls']}"
        )

        if unscored_items:
            st_after_rescore = client.get(f"/candidates/{cid}/startups").json()
            still_unscored = [x for x in st_after_rescore["startups"] if not x["scored"]]
            assert len(still_unscored) == total_startups - expected_shortlist

            target_slug = still_unscored[0]["startup_slug"]
            fit_counter["calls"] = 0
            r_det1 = client.get(f"/candidates/{cid}/startups/{target_slug}")
            assert r_det1.status_code == 200, r_det1.text
            det1 = r_det1.json()
            _assert_no_founder_leak(det1, f"GET /startups/{target_slug}")
            assert fit_counter["calls"] == 1, f"Expected 1 on-demand fit call, got {fit_counter['calls']}"
            assert det1["scored"] is True and det1["fit_status"] == "scored"
            assert det1["cache_hit"] is False
            assert (cache_root / cid / f"fit_{target_slug}.json").exists()

            # Repeat open must hit cache with 0 fit calls
            r_det2 = client.get(f"/candidates/{cid}/startups/{target_slug}")
            assert r_det2.status_code == 200
            assert r_det2.json()["cache_hit"] is True
            assert fit_counter["calls"] == 1, "Expected repeat open to hit cache cleanly"

            # Even if DB FitResultRecord for that startup is cleared, disk fit_{slug}.json cache serves with 0 LLM calls
            db = SessionLocal()
            try:
                db.query(FitResultRecord).filter(
                    FitResultRecord.candidate_id == cid,
                    FitResultRecord.startup_slug == target_slug,
                ).delete()
                db.commit()
            finally:
                db.close()

            r_det3 = client.get(f"/candidates/{cid}/startups/{target_slug}")
            assert r_det3.status_code == 200
            assert r_det3.json()["cache_hit"] is True
            assert fit_counter["calls"] == 1, "Expected disk cache fit_{slug}.json to prevent re-scoring"

            # Starting a session on an unscored startup must also score on demand and cache it
            if len(still_unscored) > 1:
                sess_slug = still_unscored[1]["startup_slug"]
                r_sess = client.post("/sessions", json={"startup_slug": sess_slug})
                assert r_sess.status_code == 201, r_sess.text
                assert fit_counter["calls"] == 2
                r_sess_det = client.get(f"/candidates/{cid}/startups/{sess_slug}")
                assert r_sess_det.status_code == 200
                assert r_sess_det.json()["cache_hit"] is True
                assert fit_counter["calls"] == 2

            r_st_after = client.get(f"/candidates/{cid}/startups")
            assert r_st_after.status_code == 200
            expected_now = expected_shortlist + (2 if len(still_unscored) > 1 else 1)
            assert r_st_after.json()["scored_count"] == expected_now

        print(
            f"[SCALE={total_startups}] PASSED: upload_fit_calls={expected_shortlist}, "
            f"rescore_fit_calls={expected_shortlist}, cache & on-demand verified."
        )


def main() -> None:
    _test_unit_shortlist_rules()
    _test_on_demand_quota_cap()
    for count in (6, 40, 200):
        _run_scale_scenario(count)
    print("All shortlist & scale tests passed (6, 40, 200 startups).")


if __name__ == "__main__":
    main()
