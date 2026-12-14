import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient
from pypdf import PdfWriter


def _sample_pdf_bytes() -> bytes:
    buf = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.write(buf)
    return buf.getvalue()


class TestKnockFiltersAndFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls._db_path = os.path.join(cls._tmp_dir.name, "unit_knock.db")
        os.environ["DATABASE_URL"] = f"sqlite:///{cls._db_path}"
        os.environ["OFFLINE_STUBS"] = "1"
        os.environ["ENV"] = "development"

        from backend.app.schemas import EvidenceRef, FitMatch, FitResult
        from backend.app.services import fit_scorer, pipeline
        from backend.app.services.offline_stubs import install_offline_stubs

        cls._orig_startups_dir = pipeline.STARTUPS_DIR
        install_offline_stubs(use_fixture_startups=False)
        from backend.app.main import app

        pipeline.STARTUPS_DIR = Path(__file__).resolve().parents[2] / "data" / "startups"
        cls._orig_score_fit = pipeline.score_fit

        def _real_catalog_stub_fit(
            report,
            startup,
            interest_domains=None,
            project_domains=None,
        ):
            if startup.slug == "cropin":
                prob_id = (
                    startup.hard_problems[0].id
                    if startup.hard_problems
                    else "ci-phenology-drift"
                )
                fit = FitResult(
                    startup_slug="cropin",
                    domain_fit=0.86,
                    skill_fit=0.81,
                    overall=0.8375,
                    weak_match=False,
                    matches=[
                        FitMatch(
                            project_name="EdgeSync",
                            matched_repo=(
                                report.projects[0].repo
                                if report and report.projects
                                else "offline/edgesync"
                            ),
                            startup_problem_id=prob_id,
                            tech_overlap=["Python", "FastAPI"],
                            tech_overlap_sources={
                                "Python": "language",
                                "FastAPI": "dependency",
                            },
                            relation="direct",
                            evidence_refs=[
                                EvidenceRef(kind="file", detail="edgesync/outbox.py:42")
                            ],
                            explanation="Direct Python/FastAPI service and offline edge sync overlap",
                        )
                    ],
                    gaps=[],
                    llm_calls=1,
                    model="offline-stub",
                    prompt_version="offline-v1",
                )
                return fit_scorer.apply_startup_interest_ranking(
                    fit, startup, interest_domains
                )
            return cls._orig_score_fit(
                report,
                startup,
                interest_domains=interest_domains,
                project_domains=project_domains,
            )

        pipeline.score_fit = _real_catalog_stub_fit
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        from backend.app.services import pipeline

        pipeline.STARTUPS_DIR = cls._orig_startups_dir
        pipeline.score_fit = cls._orig_score_fit
        cls._tmp_dir.cleanup()

    def _create_verified_candidate(self, username: str = "dev-tester") -> str:
        r_login = self.client.get(f"/auth/dev-login?user={username}")
        self.assertEqual(r_login.status_code, 200, r_login.text)
        cid = r_login.json()["candidate"]["id"]

        headers = {"Origin": "http://localhost:3003"}
        r_cand = self.client.post(
            "/candidates",
            json={"processing_notice_accepted": True, "data_consent": False},
            headers=headers,
        )
        self.assertEqual(r_cand.status_code, 201, r_cand.text)

        r_an = self.client.post(
            f"/candidates/{cid}/analyze",
            files={"file": ("resume.pdf", _sample_pdf_bytes(), "application/pdf")},
            headers=headers,
        )
        self.assertEqual(r_an.status_code, 202, r_an.text)

        r_get = self.client.get(f"/candidates/{cid}/analysis")
        self.assertEqual(r_get.status_code, 200, r_get.text)
        self.assertEqual(r_get.json()["status"], "done")
        return cid

    def test_all_startups_have_complete_real_discovery_metadata(self):
        from backend.app.services.domain_taxonomy import get_domain_map
        from backend.app.services.knock_filters import get_startup_facts
        from backend.app.services.pipeline import load_all_startups

        dom_map = get_domain_map()
        startups = load_all_startups()
        self.assertEqual(len(startups), 20)
        by_slug = {sp.slug: sp for sp in startups}

        for sp in startups:
            raw_blob = json.dumps(sp.model_dump()).lower()
            self.assertNotIn("example.com", raw_blob, sp.slug)
            self.assertNotIn("_fake", raw_blob, sp.slug)

            facts = get_startup_facts(sp, dom_map)
            self.assertNotEqual(facts["started_in"], "Undisclosed", sp.slug)
            self.assertNotEqual(facts["funding_stage"], "Undisclosed", sp.slug)
            self.assertNotEqual(facts["founded_era"], "Unknown", sp.slug)
            self.assertTrue(
                facts["investment"] and "undisclosed" not in facts["investment"].lower(),
                sp.slug,
            )
            self.assertTrue(facts["has_founder_contact"], sp.slug)

            # Ensure private founder fields are not leaked pre-unlock
            founder = facts.get("founder") or {}
            self.assertNotIn("email", founder)
            self.assertNotIn("x_handle", founder)

        # Spot-check 2025-2026 verified startup facts against stale CSV overrides
        self.assertEqual(
            get_startup_facts(by_slug["portkey-ai"], dom_map)["funding_stage"],
            "Acquired",
        )
        self.assertIn(
            "palo alto networks",
            get_startup_facts(by_slug["portkey-ai"], dom_map)["investment"].lower(),
        )
        self.assertIsNone(by_slug["portkey-ai"].founder.email)
        self.assertIn("2026", get_startup_facts(by_slug["exponent-energy"], dom_map)["investment"])
        self.assertIn("2026", get_startup_facts(by_slug["cloudsek"], dom_map)["investment"])
        self.assertEqual(
            get_startup_facts(by_slug["fyllo"], dom_map)["funding_stage"],
            "Series A",
        )
        self.assertEqual(get_startup_facts(by_slug["cropin"], dom_map)["started_in"], "2010")

    def test_discovery_filters_direct_knock_outreach_and_proof_card(self):
        cid = self._create_verified_candidate("dev-knock-suite")
        headers = {"Origin": "http://localhost:3003"}
        try:
            r_list = self.client.get(f"/candidates/{cid}/startups")
            self.assertEqual(r_list.status_code, 200, r_list.text)
            payload = r_list.json()
            self.assertEqual(payload["all_startups_count"], 20)
            self.assertIn("filter_options", payload)
            self.assertGreaterEqual(payload["eligible_count"], 1)

            # Query filters work cleanly across real startup metadata
            r_acq = self.client.get(f"/candidates/{cid}/startups?stage=Acquired")
            self.assertEqual(r_acq.status_code, 200)
            acq_slugs = [s["startup_slug"] for s in r_acq.json()["startups"]]
            self.assertEqual(acq_slugs, ["portkey-ai"])

            r_elig = self.client.get(f"/candidates/{cid}/startups?eligible_only=true")
            self.assertEqual(r_elig.status_code, 200)
            self.assertGreaterEqual(len(r_elig.json()["startups"]), 1)
            for item in r_elig.json()["startups"]:
                self.assertTrue(item["eligibility"]["eligible"])

            # Weak-match real startup is blocked with 403 by eligibility filters
            r_weak = self.client.post(
                f"/candidates/{cid}/startups/exponent-energy/knock",
                json={},
                headers=headers,
            )
            self.assertEqual(r_weak.status_code, 403, r_weak.text)

            # Qualified real startup unlocks directly without any timed quiz or weekly cap
            r_ok = self.client.post(
                f"/candidates/{cid}/startups/cropin/knock",
                json={"custom_note": "Interested in edge field segmentation models."},
                headers=headers,
            )
            self.assertEqual(r_ok.status_code, 200, r_ok.text)
            kn = r_ok.json()
            self.assertTrue(kn["unlocked"])
            self.assertFalse(kn["already_unlocked"])
            self.assertIsNotNone(kn["session_id"])
            self.assertEqual(kn["founder"]["email"], "info@cropin.com")
            self.assertIsNotNone(kn["outreach_draft"])
            self.assertIsNotNone(kn["founder_inbox_preview"])

            # Repeat knock is idempotent (no 429 cooldown)
            r_rep = self.client.post(
                f"/candidates/{cid}/startups/cropin/knock",
                json={},
                headers=headers,
            )
            self.assertEqual(r_rep.status_code, 200, r_rep.text)
            self.assertTrue(r_rep.json()["already_unlocked"])

            # Unlocks list persists unlocked real startup
            r_unl = self.client.get(f"/candidates/{cid}/unlocks")
            self.assertEqual(r_unl.status_code, 200)
            self.assertEqual(len(r_unl.json()["unlocks"]), 1)
            self.assertEqual(r_unl.json()["unlocks"][0]["startup_slug"], "cropin")

            # Proof card preview + approve renders without quiz N/A text
            r_prev = self.client.post(
                f"/candidates/{cid}/proof-cards",
                json={"session_id": kn["session_id"], "approve": False},
                headers=headers,
            )
            self.assertEqual(r_prev.status_code, 200, r_prev.text)
            digest = r_prev.json()["preview_digest"]

            r_app = self.client.post(
                f"/candidates/{cid}/proof-cards",
                json={
                    "session_id": kn["session_id"],
                    "approve": True,
                    "preview_digest": digest,
                },
                headers=headers,
            )
            self.assertEqual(r_app.status_code, 201, r_app.text)
            tok = r_app.json()["token"]

            r_html = self.client.get(f"/proof/{tok}")
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("Public GitHub Evidence", r_html.text)
            self.assertNotIn("Assessment score: <strong>N/A</strong>", r_html.text)

            # Interests update with skip_rescore=true works cleanly
            r_int = self.client.put(
                f"/candidates/{cid}/interests?skip_rescore=true",
                json={"interest_domains": ["applied-ml-vision"]},
                headers=headers,
            )
            self.assertEqual(r_int.status_code, 200, r_int.text)
        finally:
            self.client.delete(f"/candidates/{cid}", headers=headers)


if __name__ == "__main__":
    unittest.main()
