from typing import Any

from backend.app.config import settings
from backend.app.schemas import ClaimResult, EvidenceReport, StartupProfile, Verdict
from backend.app.services.domain_taxonomy import get_adjacent_slugs, get_domain_name

_ALIAS_MAP = {
    "nodejs": "node.js",
    "node": "node.js",
    "nextjs": "next.js",
    "reactjs": "react",
    "postgres": "postgresql",
    "scikit learn": "scikit-learn",
    "sklearn": "scikit-learn",
    "opencv-python": "opencv",
    "opencv-python-headless": "opencv",
    "cv2": "opencv",
    "onnx": "onnx runtime",
    "onnxruntime": "onnx runtime",
}


def _norm_tech(raw: str) -> str:
    clean = " ".join((raw or "").strip().lower().split())
    return _ALIAS_MAP.get(clean, clean)


def _verdict_weight(verdict_val: str) -> float:
    up = (verdict_val or "").strip().upper()
    if up == Verdict.STRONG.value:
        return settings.fit_strong_weight
    if up == Verdict.MODERATE.value:
        return settings.fit_moderate_weight
    return 0.0


def _iter_verified_claim_dicts(verified_claims: EvidenceReport | list[Any] | None) -> list[dict]:
    if verified_claims is None:
        return []

    raw_items: list[Any]
    if isinstance(verified_claims, EvidenceReport):
        raw_items = list(verified_claims.results or [])
    elif isinstance(verified_claims, list):
        raw_items = verified_claims
    else:
        raw_items = list(getattr(verified_claims, "results", []) or [])

    out: list[dict] = []
    for item in raw_items:
        if isinstance(item, ClaimResult):
            if item.verdict not in (Verdict.STRONG, Verdict.MODERATE) or not item.evidence:
                continue
            out.append(
                {
                    "project_name": item.project_name,
                    "verdict": item.verdict.value,
                    "evidence": [{"kind": e.kind, "detail": e.detail} for e in item.evidence],
                }
            )
        elif isinstance(item, dict):
            ev_list = item.get("evidence") or []
            if not ev_list:
                continue
            verdict_raw = item.get("verdict")
            if verdict_raw is not None:
                v_str = verdict_raw.value if hasattr(verdict_raw, "value") else str(verdict_raw)
                if v_str.upper() not in (Verdict.STRONG.value, Verdict.MODERATE.value):
                    continue
            else:
                v_str = Verdict.STRONG.value
            out.append(
                {
                    "project_name": str(item.get("project_name") or ""),
                    "verdict": v_str,
                    "evidence": list(ev_list),
                }
            )
    return out


def _extract_verified_tech_maps(
    verified_claims: EvidenceReport | list[Any] | None,
) -> tuple[dict[str, float], dict[str, float]]:
    dep_weights: dict[str, float] = {}
    lang_weights: dict[str, float] = {}

    for claim in _iter_verified_claim_dicts(verified_claims):
        vw = _verdict_weight(claim["verdict"])
        if vw <= 0.0:
            continue
        for ev in claim.get("evidence") or []:
            kind = str(ev.get("kind") if isinstance(ev, dict) else getattr(ev, "kind", "")).strip().lower()
            detail = str(ev.get("detail") if isinstance(ev, dict) else getattr(ev, "detail", "")).strip()
            if not detail:
                continue
            key = _norm_tech(detail)
            if kind == "dependency":
                if vw > dep_weights.get(key, 0.0):
                    dep_weights[key] = vw
            elif kind == "language":
                if vw > lang_weights.get(key, 0.0):
                    lang_weights[key] = vw

    return dep_weights, lang_weights


def _score_single_startup(
    startup: StartupProfile,
    selected_interests: list[str],
    adjacent_by_interest: dict[str, set[str]],
    dep_weights: dict[str, float],
    lang_weights: dict[str, float],
) -> dict[str, Any]:
    reasons: list[str] = []
    dom_name = (
        "Outside the supported domains"
        if startup.domain == "other"
        else get_domain_name(startup.domain)
    )
    is_unclassified_other = startup.domain == "other"

    in_interests = False
    interest_rank: int | None = None
    if is_unclassified_other:
        domain_relation = "outside_supported_domains"
        domain_score = 0.0
        reasons.append("Outside the supported domains (no domain boost)")
    elif selected_interests:
        domain_relation = "other"
        domain_score = settings.shortlist_other_domain_weight
        if startup.domain in selected_interests:
            in_interests = True
            interest_rank = selected_interests.index(startup.domain) + 1
            domain_relation = "in_domain"
            domain_score = settings.shortlist_domain_match_weight
            reasons.append(
                f"Matches #{interest_rank} interest '{dom_name}' (+{domain_score:.2f})"
            )
        else:
            matched_adj = [
                sel
                for sel in selected_interests
                if startup.domain in adjacent_by_interest.get(sel, set())
            ]
            if matched_adj:
                domain_relation = "adjacent"
                domain_score = settings.shortlist_adjacent_domain_weight
                adj_names = ", ".join(get_domain_name(s) for s in matched_adj)
                reasons.append(
                    f"Adjacent domain '{dom_name}' to {adj_names} (+{domain_score:.2f})"
                )
            else:
                reasons.append(f"Outside selected interests ('{dom_name}')")
    else:
        domain_relation = "unselected"
        domain_score = 0.0
        reasons.append(f"Domain '{dom_name}' (no interests selected)")

    dep_w = max(0.0, settings.shortlist_dependency_weight)
    lang_w = max(0.0, settings.shortlist_language_weight)
    matched_deps: list[str] = []
    matched_langs: list[str] = []
    seen_tech: set[str] = set()
    tech_sum = 0.0

    for tech in startup.tech_stack or []:
        t_clean = (tech or "").strip()
        t_norm = _norm_tech(t_clean)
        if not t_norm or t_norm in seen_tech:
            continue
        seen_tech.add(t_norm)
        if t_norm in dep_weights:
            matched_deps.append(t_clean)
            tech_sum += dep_weights[t_norm] * dep_w
        elif t_norm in lang_weights:
            matched_langs.append(t_clean)
            tech_sum += lang_weights[t_norm] * lang_w

    stack_len = max(1, len(seen_tech))
    tech_score = tech_sum / stack_len

    if matched_deps:
        reasons.append(
            f"Verified dependencies overlap ({', '.join(matched_deps)}; w={dep_w:.2f})"
        )
    if matched_langs:
        reasons.append(
            f"Verified languages overlap ({', '.join(matched_langs)}; lower w={lang_w:.2f})"
        )
    if not matched_deps and not matched_langs:
        reasons.append("No verified dependency or language overlap")

    total_score = round(domain_score + tech_score, 4)
    return {
        "startup": startup,
        "startup_slug": startup.slug,
        "name": startup.name,
        "domain": startup.domain,
        "score": total_score,
        "domain_score": round(domain_score, 4),
        "tech_score": round(tech_score, 4),
        "domain_relation": domain_relation,
        "in_interests": in_interests,
        "interest_rank": interest_rank,
        "matched_dependencies": matched_deps,
        "matched_languages": matched_langs,
        "reasons": reasons,
        "reason": "; ".join(reasons),
    }


def shortlist_startups(
    candidate_interests: list[str] | None,
    verified_claims: EvidenceReport | list[Any] | None,
    startups: list[StartupProfile],
    n: int = 12,
) -> list[dict[str, Any]]:
    """Deterministically rank startups with no LLM calls, keeping >= 3 outside interests."""
    if not startups or n <= 0:
        return []

    selected = [
        d.strip()
        for d in (candidate_interests or [])
        if isinstance(d, str) and d.strip() and d.strip() != "other"
    ]
    adjacent_by_interest = {slug: get_adjacent_slugs(slug) for slug in selected}
    dep_weights, lang_weights = _extract_verified_tech_maps(verified_claims)

    scored = [
        _score_single_startup(
            startup=st,
            selected_interests=selected,
            adjacent_by_interest=adjacent_by_interest,
            dep_weights=dep_weights,
            lang_weights=lang_weights,
        )
        for st in startups
    ]

    # Deterministic descending rank; lower interest_rank (#1 before #2/#3) breaks domain ties,
    # and classified taxonomy domains break ties ahead of unclassified 'other' startups.
    def _sort_key(item: dict[str, Any]) -> tuple:
        rank_ord = item["interest_rank"] if item["interest_rank"] is not None else 999
        unclassified_ord = 1 if item["domain"] == "other" else 0
        return (
            -item["score"],
            -item["domain_score"],
            -item["tech_score"],
            unclassified_ord,
            rank_ord,
            item["startup_slug"],
        )

    scored.sort(key=_sort_key)

    limit = min(int(n), len(scored))
    min_outside = min(max(0, int(settings.fit_shortlist_min_outside_interests)), limit)

    outside_pool = [item for item in scored if not item["in_interests"]]
    in_pool = [item for item in scored if item["in_interests"]]

    reserved_outside = outside_pool[:min_outside]
    chosen_slugs = {item["startup_slug"] for item in reserved_outside}

    remaining_slots = limit - len(reserved_outside)
    rest_ordered = [item for item in scored if item["startup_slug"] not in chosen_slugs]
    top_rest = rest_ordered[:remaining_slots]

    initial_top_slugs = {item["startup_slug"] for item in scored[:limit]}
    combined = top_rest + reserved_outside
    for item in combined:
        if not item["in_interests"] and item["startup_slug"] not in initial_top_slugs:
            item["reasons"].append("Included for outside-interest diversity (>=3 outside interests)")
            item["reason"] = "; ".join(item["reasons"])

    combined.sort(key=_sort_key)
    for idx, item in enumerate(combined, start=1):
        item["shortlist_rank"] = idx
    return combined
