from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

DOMAINS_PATH = Path(__file__).resolve().parents[3] / "data" / "domains.json"


@lru_cache(maxsize=1)
def load_domains() -> tuple[dict[str, Any], ...]:
    raw = json.loads(DOMAINS_PATH.read_text(encoding="utf-8"))
    if not isinstance(raw, list) or len(raw) not in (10, 11):
        raise ValueError(f"Expected 10 or 11 domains in {DOMAINS_PATH}")

    seen: set[str] = set()
    cleaned: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError("Invalid domain entry in domains.json")
        slug = str(entry.get("slug") or "").strip()
        name = str(entry.get("name") or "").strip()
        desc = str(entry.get("description") or "").strip()
        adj = [str(a).strip() for a in (entry.get("adjacent") or []) if str(a).strip()]
        raw_ind = entry.get("indicators") if isinstance(entry.get("indicators"), dict) else {}
        indicators = {
            "dependencies": [str(x).strip() for x in (raw_ind.get("dependencies") or []) if str(x).strip()],
            "languages": [str(x).strip() for x in (raw_ind.get("languages") or []) if str(x).strip()],
            "topics": [str(x).strip() for x in (raw_ind.get("topics") or []) if str(x).strip()],
            "file_keywords": [str(x).strip() for x in (raw_ind.get("file_keywords") or []) if str(x).strip()],
        }
        if not slug or not name or not desc:
            raise ValueError(f"Domain entry missing slug/name/description: {entry}")
        if slug in seen:
            raise ValueError(f"Duplicate domain slug in domains.json: {slug}")
        seen.add(slug)
        cleaned.append(
            {
                "slug": slug,
                "name": name,
                "description": desc,
                "adjacent": adj,
                "indicators": indicators,
            }
        )

    for entry in cleaned:
        for adj_slug in entry["adjacent"]:
            if adj_slug not in seen or adj_slug == entry["slug"]:
                raise ValueError(f"Invalid adjacent slug {adj_slug!r} on domain {entry['slug']!r}")

    return tuple(cleaned)


def get_domain_map() -> dict[str, dict[str, Any]]:
    return {d["slug"]: dict(d) for d in load_domains()}


def get_domain_slugs() -> set[str]:
    return {d["slug"] for d in load_domains()}


def is_selectable_domain(slug: str) -> bool:
    return (slug or "").strip() != "other"


def get_selectable_domains() -> tuple[dict[str, Any], ...]:
    return tuple(d for d in load_domains() if is_selectable_domain(d["slug"]))


def get_selectable_domain_slugs() -> set[str]:
    return {d["slug"] for d in get_selectable_domains()}


def get_domain_name(slug: str) -> str:
    entry = get_domain_map().get(slug)
    return entry["name"] if entry else slug


def get_adjacent_slugs(slug: str) -> set[str]:
    entry = get_domain_map().get(slug)
    return set(entry["adjacent"]) if entry else set()


def get_domain_indicators(slug: str) -> dict[str, list[str]]:
    entry = get_domain_map().get(slug)
    return dict(entry.get("indicators") or {}) if entry else {}


def find_matching_domain_indicators(
    evidence_items: list[Any],
    domain_slug: str,
) -> list[str]:
    ind = get_domain_indicators(domain_slug)
    deps = [d.lower() for d in ind.get("dependencies", [])]
    langs = [l.lower() for l in ind.get("languages", [])]
    topics = [t.lower() for t in ind.get("topics", [])]
    file_kws = [k.lower() for k in ind.get("file_keywords", [])]

    matched: list[str] = []
    for item in evidence_items:
        kind = str(item.get("kind") if isinstance(item, dict) else getattr(item, "kind", "")).strip().lower()
        detail = str(item.get("detail") if isinstance(item, dict) else getattr(item, "detail", "")).strip()
        d_low = detail.lower()
        if not d_low:
            continue

        hit: str | None = None
        if kind == "dependency":
            d_parts = set(re.split(r"[\s_\-]+", d_low))
            for cand in deps:
                if (
                    d_low == cand
                    or cand in d_parts
                    or d_low.startswith(cand + "-")
                    or d_low.startswith(cand + "_")
                ):
                    hit = cand
                    break
        elif kind == "language":
            for cand in langs:
                if d_low == cand:
                    hit = cand
                    break
        elif kind == "topic":
            d_norm = d_low.replace("_", "-")
            for cand in topics:
                c_norm = cand.replace("_", "-")
                if d_norm == c_norm or c_norm in d_norm.split("-"):
                    hit = cand
                    break
        elif kind == "file":
            for kw in file_kws:
                if kw in d_low:
                    hit = kw
                    break
        elif kind == "readme":
            words = set(re.findall(r"[a-z0-9_+#.\-]+", d_low))
            plain_words = set(re.findall(r"[a-z0-9]+", d_low))
            for pool in (deps, topics, file_kws):
                for cand in pool:
                    if len(cand) < 3:
                        continue
                    if cand in words or cand in plain_words:
                        hit = cand
                        break
                if hit:
                    break

        if hit and f"{kind}:{hit}" not in matched:
            matched.append(f"{kind}:{hit}")

    return matched


def classify_domain_relation(
    project_domains: list[str],
    selected_domains: list[str],
) -> str:
    clean_selected = [d.strip() for d in selected_domains if d and d.strip()]
    if not clean_selected:
        return "in_domain"

    proj_set = {d.strip() for d in project_domains if d and d.strip()}
    sel_set = set(clean_selected)
    if proj_set & sel_set:
        return "in_domain"

    adj_union: set[str] = set()
    for sel in clean_selected:
        adj_union.update(get_adjacent_slugs(sel))
    if proj_set & adj_union:
        return "adjacent"

    return "other"


def build_closest_verified_work(
    report: Any | None,
    project_domains: dict[str, list[str]] | None = None,
) -> list[str]:
    if report is None:
        return []
    dom_map = get_domain_map()
    proj_tags = {k.strip().lower(): v for k, v in (project_domains or {}).items()}
    items: list[str] = []
    seen: set[str] = set()

    for ps in getattr(report, "projects", []) or []:
        if not getattr(ps, "evidenced", False) or getattr(ps, "not_owned", False):
            continue
        key = ps.project_name.strip().lower()
        seen.add(key)
        tags = proj_tags.get(key, [])
        tag_str = ", ".join(dom_map[t]["name"] if t in dom_map else t for t in tags) if tags else "untagged"
        items.append(f"{ps.project_name} [{tag_str}]: {ps.evidenced_reason}")

    if not items:
        by_proj: dict[str, list[str]] = {}
        for r in getattr(report, "results", []) or []:
            if getattr(r, "not_owned", False):
                continue
            verdict_val = r.verdict.value if hasattr(r.verdict, "value") else str(r.verdict)
            if verdict_val in ("STRONG", "MODERATE"):
                by_proj.setdefault(r.project_name, []).append(r.claim_text)
        for pname, claims in list(by_proj.items())[:3]:
            key = pname.strip().lower()
            if key in seen:
                continue
            tags = proj_tags.get(key, [])
            tag_str = ", ".join(dom_map[t]["name"] if t in dom_map else t for t in tags) if tags else "untagged"
            items.append(f"{pname} [{tag_str}]: {'; '.join(claims[:2])}")

    return items[:5]


def compute_in_domain_summary(
    report: Any | None,
    project_domains: dict[str, list[str]] | None,
    selected_domains: list[str] | None,
    target_domain: str | None = None,
) -> dict[str, Any]:
    dom_map = get_domain_map()
    clean_selected = [d for d in (selected_domains or []) if d in dom_map and is_selectable_domain(d)]
    proj_tags = {k.strip().lower(): list(v) for k, v in (project_domains or {}).items()}

    verified_projects: list[str] = []
    if report is not None:
        for ps in getattr(report, "projects", []) or []:
            if getattr(ps, "evidenced", False) and not getattr(ps, "not_owned", False):
                verified_projects.append(ps.project_name)

    selected_set = set(clean_selected)
    in_domain_names: list[str] = []
    for pname in verified_projects:
        tags = set(proj_tags.get(pname.strip().lower(), []))
        if tags & selected_set:
            in_domain_names.append(pname)

    per_selected: list[dict[str, Any]] = []
    empty_selected: list[str] = []
    for slug in clean_selected:
        matching = [
            pname
            for pname in verified_projects
            if slug in proj_tags.get(pname.strip().lower(), [])
        ]
        if not matching:
            empty_selected.append(slug)
        per_selected.append(
            {
                "domain": slug,
                "name": dom_map[slug]["name"],
                "verified_projects": len(matching),
                "projects": matching,
            }
        )

    effective_count = len(in_domain_names)
    target_projects: list[str] | None = None
    if target_domain and target_domain in selected_set:
        target_projects = [
            pname
            for pname in verified_projects
            if target_domain in proj_tags.get(pname.strip().lower(), [])
        ]
        effective_count = len(target_projects)

    closest = build_closest_verified_work(report, project_domains)

    if not clean_selected:
        message = "No domains of interest selected yet."
    elif target_domain and target_domain in selected_set and effective_count == 0:
        t_name = dom_map[target_domain]["name"]
        message = (
            f"You have 0 verified projects in selected domain '{t_name}' ({target_domain}). "
            "Domain selection is a preference only and is not treated as evidence."
        )
    elif len(in_domain_names) == 0:
        names = ", ".join(dom_map[s]["name"] for s in clean_selected)
        message = (
            f"You have 0 verified projects in your selected domain(s) ({names}). "
            "Domain selection is a preference only and is not treated as evidence."
        )
    elif empty_selected:
        empty_names = ", ".join(dom_map[s]["name"] for s in empty_selected)
        message = (
            f"{len(in_domain_names)} verified project(s) match your selected domains; "
            f"no verified projects yet in: {empty_names}. "
            "Domain selection is not treated as evidence."
        )
    else:
        message = (
            f"{len(in_domain_names)} verified project(s) match your selected domain(s)."
        )

    return {
        "selected_domains": clean_selected,
        "in_domain_verified_projects": effective_count if clean_selected else None,
        "total_in_domain_verified_projects": len(in_domain_names) if clean_selected else None,
        "in_domain_project_names": target_projects if target_projects is not None else in_domain_names,
        "total_verified_projects": len(verified_projects),
        "empty_selected_domains": empty_selected,
        "per_selected_domain": per_selected,
        "closest_verified_work": closest if (empty_selected or effective_count == 0) else [],
        "message": message,
        "selection_treated_as_evidence": False,
    }
