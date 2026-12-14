import csv
from functools import lru_cache
import glob
import json
from pathlib import Path
import re
from typing import Any

from backend.app.config import BASE_DIR, settings
from backend.app.schemas import EvidenceReport, FitResult, StartupProfile, Verdict
from backend.app.services.outreach_drafter import (
    PROOF_CARD_PLACEHOLDER,
    PROMPT_VERSION as OUTREACH_PROMPT_VERSION,
    build_copy_ready_text,
    build_mailto_link,
    count_words,
    validate_outreach_draft,
)


_PLACEHOLDER_VALUES = {"", "undisclosed", "undisclosed ()", "n/a", "na", "none", "unknown", "-"}


def _is_meaningful(val: str | None) -> bool:
    return bool(val and val.strip().lower() not in _PLACEHOLDER_VALUES)


def _normalize_funding_stage(raw_stage: str, raw_investment: str) -> str:
    for source in (raw_stage.lower(), raw_investment.lower()):
        if "acquired" in source:
            return "Acquired"
        if "series c" in source or "series d" in source or "series e" in source:
            return "Series B+"
        if "series b" in source:
            return "Series B+"
        if "series a" in source:
            return "Series A"
        if "pre-seed" in source or "pre seed" in source:
            return "Pre-Seed"
        if "seed" in source or "early" in source or "angel" in source:
            return "Seed"
        if "bootstrap" in source:
            return "Bootstrapped"
        if "established" in source or "growth" in source:
            return "Series B+"
    return "Undisclosed"


def _compute_founded_era(started_in: str | None) -> str:
    if not started_in:
        return "Unknown"
    try:
        yr = int(started_in)
    except ValueError:
        return "Unknown"
    if yr >= 2022:
        return "2022+"
    if yr >= 2018:
        return "2018-2021"
    return "Pre-2018"


@lru_cache(maxsize=1)
def _load_csv_facts_index() -> dict[str, dict[str, str]]:
    """Index curated CSV startup metadata by slug and normalized company name."""
    base = Path(BASE_DIR)
    csv_files = [
        base / "data" / "indian_startups_pool_a_batch1.csv",
        base / "data" / "all_pools_1400_startups.csv",
        base / "data" / "manually_verified_500_startups.csv",
        base / "data" / "master_startups_2600_plus.csv",
        base / "data" / "seed_india_40.csv",
    ]
    index: dict[str, dict[str, str]] = {}
    field_map = [
        ("company_name", "company_name"),
        ("name", "company_name"),
        ("headquarters", "headquarters"),
        ("verified_hq", "headquarters"),
        ("funding_stage", "funding_stage"),
        ("latest_funding_round", "funding_stage"),
        ("stage", "funding_stage"),
        ("investment_and_funding", "investment"),
        ("funding_amount", "investment"),
        ("verified_funding", "investment"),
        ("funding_total_usd", "investment"),
        ("lead_investors", "lead_investors"),
        ("verified_investors", "lead_investors"),
        ("institutional_investors", "lead_investors"),
        ("employee_count", "growth"),
        ("scalability_indicator", "growth"),
        ("what_they_are_working_on", "current_project"),
        ("what_it_does", "current_project"),
        ("business_summary", "current_project"),
        ("founders_and_owners", "founders"),
        ("verified_founders", "founders"),
        ("founders", "founders"),
        ("website", "website"),
        ("official_website", "website"),
        ("canonical_url", "website"),
        ("founding_year", "founding_year"),
        ("legitimacy_check_2_domain_age_whois", "domain_age_str"),
    ]

    for p in csv_files:
        if not p.exists():
            continue
        try:
            with p.open(encoding="utf-8", errors="ignore") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    s_slug = (row.get("slug") or row.get("company_slug") or "").lower().strip()
                    c_name = (row.get("company_name") or row.get("name") or "").lower().strip()
                    keys = [k for k in (s_slug, c_name) if k]
                    if not keys:
                        continue
                    for key in keys:
                        bucket = index.setdefault(key, {})
                        for k_in, k_out in field_map:
                            val = (row.get(k_in) or "").strip()
                            if _is_meaningful(val) and not _is_meaningful(bucket.get(k_out)):
                                bucket[k_out] = val
        except Exception:
            continue
    return index


def get_startup_facts(startup: StartupProfile, dom_map: dict[str, dict]) -> dict[str, Any]:
    """Gather clean, factual startup details for discovery filters and company briefs."""
    base = Path(BASE_DIR)
    slug = startup.slug
    csv_index = _load_csv_facts_index()
    csv_facts = dict(
        csv_index.get(slug.lower())
        or csv_index.get(startup.name.lower())
        or {}
    )

    started_in = (startup.started_in or csv_facts.get("founding_year") or "").strip()
    if not started_in and csv_facts.get("domain_age_str"):
        ym = re.search(r"\b(19\d\d|20\d\d)\b", csv_facts["domain_age_str"])
        if ym:
            started_in = ym.group(1)
    if not started_in and slug == "cropin":
        started_in = "2010"

    brief_cache = base / "samples" / ".cache" / "brief_sources"
    cache_files = glob.glob(str(brief_cache / f"*{slug}*page*.json"))
    website = startup.website or csv_facts.get("website") or None
    scraped_title = None
    scraped_desc = None
    if cache_files:
        try:
            cd = json.loads(Path(cache_files[0]).read_text(encoding="utf-8"))
            if not website:
                website = cd.get("url")
            body = cd.get("body", "")
            tm = re.search(r"<title>(.*?)</title>", body, re.IGNORECASE)
            dm = re.search(
                r"<meta[^>]*name=[\"']description[\"'][^>]*content=[\"'](.*?)[\"']",
                body,
                re.IGNORECASE,
            )
            scraped_title = tm.group(1).strip() if tm else None
            scraped_desc = dm.group(1).strip() if dm else None
        except Exception:
            pass

    brief_data = None
    for b_path in [
        base / "data" / "briefs" / f"{slug}.json",
        base / "data" / "briefs" / "_staging" / f"{slug}.json",
    ]:
        if b_path.exists():
            try:
                b_raw = json.loads(b_path.read_text(encoding="utf-8"))
                if not website and b_raw.get("website"):
                    website = b_raw.get("website")
                brief_data = b_raw
                break
            except Exception:
                pass

    terms_path = base / "samples" / ".cache" / f"problem_terms_{slug}.json"
    terms_map = json.loads(terms_path.read_text(encoding="utf-8")) if terms_path.exists() else {}
    phases_path = base / "samples" / ".cache" / f"problem_phases_{slug}.json"
    phases_map = json.loads(phases_path.read_text(encoding="utf-8")) if phases_path.exists() else {}

    enriched_problems = []
    for hp in startup.hard_problems:
        p_dump = hp.model_dump() if hasattr(hp, "model_dump") else dict(hp)
        p_dump["phase"] = phases_map.get(hp.id)
        p_dump["problem_terms"] = terms_map.get(hp.id, [])
        enriched_problems.append(p_dump)

    founder_info = None
    if startup.founder:
        founder_info = {
            "name": startup.founder.name,
            "role": startup.founder.role,
            "linkedin": startup.founder.linkedin,
            "has_email": bool((startup.founder.email or "").strip()),
        }

    dom_info = dom_map.get(startup.domain, {})
    raw_stage = startup.funding_stage or csv_facts.get("funding_stage") or ""
    raw_investment = startup.investment or csv_facts.get("investment") or ""
    funding_stage = _normalize_funding_stage(raw_stage, raw_investment)

    investment_display = raw_investment or (
        "Venture-backed (stage undisclosed)" if funding_stage == "Undisclosed" else f"{funding_stage} stage"
    )
    founders_display = (
        startup.founders
        or (f"{startup.founder.name} ({startup.founder.role})" if startup.founder else None)
        or csv_facts.get("founders")
        or "Founder details indexed"
    )

    return {
        "slug": slug,
        "name": startup.name or csv_facts.get("company_name"),
        "started_in": started_in or "Undisclosed",
        "founded_era": _compute_founded_era(started_in or None),
        "headquarters": startup.headquarters or csv_facts.get("headquarters") or "Remote / Global",
        "funding_stage": funding_stage,
        "investment": investment_display,
        "lead_investors": startup.lead_investors or csv_facts.get("lead_investors") or "Undisclosed",
        "growth": startup.growth or csv_facts.get("growth") or "Active engineering team",
        "current_project": startup.current_project or csv_facts.get("current_project") or startup.one_liner,
        "founders": founders_display,
        "one_liner": startup.one_liner,
        "domain": startup.domain,
        "domain_name": dom_info.get("name", startup.domain),
        "domain_description": dom_info.get("description", ""),
        "adjacent_domains": dom_info.get("adjacent", []),
        "tech_stack": list(startup.tech_stack),
        "website": website,
        "scraped_title": scraped_title,
        "scraped_desc": scraped_desc,
        "founder": founder_info,
        "has_founder_contact": bool(
            founder_info
            and (
                founder_info.get("has_email")
                or founder_info.get("linkedin")
                or startup.founder.x_handle
                or website
            )
        ),
        "hard_problems": enriched_problems,
        "brief": brief_data,
    }


def evaluate_knock_eligibility(
    *,
    report: EvidenceReport | None,
    repo_gate: bool,
    gate_via_dispute: bool,
    fit: FitResult | None = None,
    shortlist_meta: dict | None = None,
    already_unlocked: bool = False,
) -> dict[str, Any]:
    """Evaluate strict evidence + match filters that replace the timed quiz gate."""
    gate_passed = bool(repo_gate or gate_via_dispute)

    owned_projects = [
        p for p in (report.projects if report else [])
        if p.evidenced and not p.not_owned
    ]
    verified_results = [
        r for r in (report.results if report else [])
        if r.verdict in (Verdict.STRONG, Verdict.MODERATE)
    ]
    strong_count = sum(1 for r in verified_results if r.verdict == Verdict.STRONG)
    moderate_count = sum(1 for r in verified_results if r.verdict == Verdict.MODERATE)

    ownership_ok = bool(gate_passed and (len(owned_projects) >= 1 or gate_via_dispute))
    code_depth_ok = bool(gate_passed and len(verified_results) >= 1)

    if fit is not None:
        has_signal = bool(
            len(fit.matches or []) > 0
            or float(fit.overall or 0) > 0
            or float(fit.skill_fit or 0) > 0
            or float(fit.domain_fit or 0) > 0
        )
        fit_ok = bool(not fit.weak_match and has_signal)
        fit_pending = False
        if fit_ok:
            fit_detail = (
                f"{len(fit.matches or [])} technical match signal(s) linking your verified code "
                f"to this startup's problems."
            )
        else:
            fit_detail = (
                "No direct code or stack overlap found between your verified repositories "
                "and this startup's hard problems."
            )
    else:
        sl = shortlist_meta or {}
        deps = list(sl.get("matched_dependencies") or [])
        langs = list(sl.get("matched_languages") or [])
        has_pre_signal = bool(
            deps or langs or sl.get("in_interests") or float(sl.get("score") or 0) > 0
        )
        fit_ok = has_pre_signal
        fit_pending = True
        if deps or langs:
            fit_detail = f"Preliminary stack match: {', '.join((deps + langs)[:4])}"
        elif sl.get("in_interests"):
            fit_detail = "Matches your selected engineering interest domain."
        else:
            fit_detail = "Open brief to run full technical fit verification."

    eligible = bool(ownership_ok and code_depth_ok and fit_ok)

    blocked_reason = None
    if not ownership_ok:
        blocked_reason = "Verified code ownership filter not met across your public repositories."
    elif not code_depth_ok:
        blocked_reason = "Code depth filter not met: at least one verified STRONG/MODERATE technical claim is required."
    elif not fit_ok:
        blocked_reason = (
            "Fit threshold not met: your verified repositories do not directly overlap with "
            "this startup's engineering problems."
        )

    return {
        "eligible": eligible,
        "already_unlocked": bool(already_unlocked),
        "fit_pending": fit_pending,
        "blocked_reason": blocked_reason,
        "checks": {
            "ownership_verified": {
                "passed": ownership_ok,
                "label": "Verified Code Ownership",
                "detail": (
                    f"Authored commits verified across {len(owned_projects)} project(s)."
                    if ownership_ok
                    else "Commit authorship not substantiated across public repositories."
                ),
            },
            "code_depth_verified": {
                "passed": code_depth_ok,
                "label": "Substantive Code Evidence",
                "detail": (
                    f"{strong_count} STRONG and {moderate_count} MODERATE claims backed by code."
                    if code_depth_ok
                    else "No verified STRONG or MODERATE technical claims found."
                ),
            },
            "fit_qualified": {
                "passed": fit_ok,
                "label": "Startup Fit Filter",
                "detail": fit_detail,
            },
        },
    }


def build_fallback_outreach_draft(
    *,
    report: EvidenceReport,
    startup: StartupProfile,
    disputed_project_names: list[str] | None = None,
    forbidden_personal_terms: list[str] | None = None,
    proof_card_url: str | None = None,
    custom_note: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic grounded outreach draft (<100 words) without requiring an LLM call."""
    verified_results = [
        r for r in (report.results or [])
        if r.verdict in (Verdict.STRONG, Verdict.MODERATE)
    ]
    lead_res = verified_results[0]
    first_hp = startup.hard_problems[0] if startup.hard_problems else None

    ref_snippet = ""
    if lead_res.evidence:
        ref_snippet = lead_res.evidence[0].detail.split(":", 1)[0].strip()

    fact_str = f"{lead_res.project_name}: {lead_res.claim_text}"
    repo_label = lead_res.matched_repo or ""
    proj_prefix = (
        f"In {lead_res.project_name} ({repo_label}"
        + (f", {ref_snippet}" if ref_snippet else "")
        + ")"
        if repo_label and repo_label.lower() != lead_res.project_name.lower()
        else f"In {lead_res.project_name}" + (f" ({ref_snippet})" if ref_snippet else "")
    )
    evidence_line = f"{proj_prefix}, I built {lead_res.claim_text.rstrip('.')}."
    problem_line = (
        f"For {startup.name}'s work on {first_hp.title.lower()}, that architecture translates directly."
        if first_hp
        else f"That implementation overlaps directly with {startup.name}'s stack."
    )
    placeholder = (proof_card_url or "").strip() or PROOF_CARD_PLACEHOLDER
    note_clean = (custom_note or "").strip()

    base_body = f"{evidence_line} {problem_line} Verified code proof: {placeholder}"
    body = f"{evidence_line} {problem_line} {note_clean} Verified code proof: {placeholder}" if note_clean else base_body

    for candidate_body in ([body, base_body] if note_clean else [base_body]):
        words = candidate_body.split()
        if len(words) > settings.outreach_max_words:
            candidate_body = " ".join(words[: settings.outreach_max_words - 3]) + f" {placeholder}"
        subject = f"{startup.name}: verified {lead_res.project_name} code proof"
        try:
            validated = validate_outreach_draft(
                subject=subject,
                draft_text=candidate_body,
                report=report,
                startup=startup,
                passed_answers=[],
                disputed_project_names=disputed_project_names,
                forbidden_personal_terms=forbidden_personal_terms,
                cited_facts=[fact_str],
                hard_problem_id=first_hp.id if first_hp else None,
                require_cited_facts=True,
                allowed_proof_card_url=proof_card_url,
            )
            validated["copy_ready_text"] = build_copy_ready_text(validated["subject"], validated["draft_text"])
            validated["mailto_link"] = build_mailto_link(validated["subject"], validated["draft_text"])
            validated["word_count"] = count_words(validated["draft_text"])
            validated["model"] = "deterministic-evidence-template"
            validated["prompt_version"] = OUTREACH_PROMPT_VERSION
            return validated
        except Exception:
            if candidate_body == base_body:
                raise
    raise RuntimeError("Failed to construct fallback outreach draft.")


def build_founder_inbox_preview(
    *,
    candidate_handle: str,
    startup: StartupProfile,
    disclosure: dict[str, Any],
    report: EvidenceReport | None,
    subject: str,
    draft_text: str,
    proof_card_url: str | None = None,
    gate_path: str = "evidence",
) -> dict[str, Any]:
    """Construct a structured preview of what the startup founder receives in their inbox."""
    strong_claims = 0
    moderate_claims = 0
    verified_highlights: list[dict[str, Any]] = []
    if report:
        for res in report.results or []:
            if res.verdict == Verdict.STRONG:
                strong_claims += 1
            elif res.verdict == Verdict.MODERATE:
                moderate_claims += 1
            else:
                continue
            if len(verified_highlights) < 3:
                refs = [ev.detail.split(":", 1)[0].strip() for ev in (res.evidence or [])[:2]]
                verified_highlights.append(
                    {
                        "project_name": res.project_name,
                        "repo": res.matched_repo,
                        "strength": res.verdict.value,
                        "claim_text": res.claim_text,
                        "code_refs": [r for r in refs if r],
                    }
                )

    rendered_body = draft_text or ""
    if proof_card_url and PROOF_CARD_PLACEHOLDER in rendered_body:
        rendered_body = rendered_body.replace(PROOF_CARD_PLACEHOLDER, proof_card_url)

    return {
        "recipient_name": startup.founder.name if startup.founder else "Founder",
        "recipient_role": startup.founder.role if startup.founder else "Leadership",
        "startup_slug": startup.slug,
        "startup_name": startup.name,
        "sender_handle": f"@{candidate_handle}",
        "verification_badge": "Verified by Public GitHub Code",
        "gate_path": gate_path,
        "filter_badges": [
            "Code Ownership Verified",
            f"{strong_claims} STRONG / {moderate_claims} MODERATE Claims",
            f"Stack Match: {', '.join((startup.tech_stack or [])[:3])}",
        ],
        "verified_projects": list(disclosure.get("verified_projects") or []),
        "disputed_projects": list(disclosure.get("disputed_projects") or []),
        "verified_highlights": verified_highlights,
        "subject": subject or f"{startup.name}: verified engineering proof from @{candidate_handle}",
        "message_body": rendered_body,
        "proof_card_url": proof_card_url,
    }
