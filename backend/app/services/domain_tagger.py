import json
from pydantic import BaseModel, Field, ValidationError
from typing import Literal

from backend.app.config import settings
from backend.app.schemas import (
    DomainTaggingResult,
    GitHubProfile,
    ProjectDomainAssignment,
    ProjectDomainEvidence,
    ProjectDomainTag,
    RepoEvidence,
    ResumeProfile,
)
from backend.app.services.domain_taxonomy import get_selectable_domain_slugs, get_selectable_domains
from backend.app.services.evidence_checker import (
    _match_linked_repo,
    _parse_github_repo_key,
    _text_matches_source,
)
from backend.app.services.llm_client import call_llm, invalidate_llm_cache

PROMPT_VERSION = "v1"
MAX_DOMAINS_PER_PROJECT = 2

SYSTEM_PROMPT = (
    "You classify software repositories into up to 2 fixed domain slugs based strictly on the provided "
    "repository facts and domain taxonomy. Cite only exact facts present in each project's input. "
    "Return ONLY valid JSON."
)

OUTPUT_SCHEMA_DESC = """{
  "projects": [
    {
      "project_name": string,
      "tags": [
        {
          "domain": string,
          "evidence": [
            {
              "kind": "language" | "dependency" | "topic" | "readme" | "file",
              "detail": string
            }
          ]
        }
      ]
    }
  ]
}"""


class _LLMProjectTag(BaseModel):
    domain: str
    evidence: list[ProjectDomainEvidence] = Field(default_factory=list)


class _LLMProjectEntry(BaseModel):
    project_name: str
    tags: list[_LLMProjectTag] = Field(default_factory=list)


class _LLMDomainTaggingOutput(BaseModel):
    projects: list[_LLMProjectEntry] = Field(default_factory=list)


def _strip_code_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        first_nl = text.find("\n")
        if first_nl != -1:
            text = text[first_nl + 1 :]
        if text.endswith("```"):
            text = text[:-3]
    return text.strip()


def normalize_tag_source(
    source: str | None,
) -> Literal["llm-tagged", "candidate-corrected", "candidate-corrected, unverified"]:
    if source == "candidate-corrected, unverified":
        return "candidate-corrected, unverified"
    if source == "candidate-corrected":
        return "candidate-corrected"
    return "llm-tagged"


def repo_has_domain_facts(repo: RepoEvidence | None) -> bool:
    return _repo_has_facts(repo)


def validate_domain_evidence_item(
    ev: ProjectDomainEvidence,
    repo: RepoEvidence,
) -> ProjectDomainEvidence | None:
    return _validate_evidence_item(ev, repo)


def repo_evidence_options(repo: RepoEvidence | None) -> list[dict[str, str]]:
    if not _repo_has_facts(repo):
        return []
    assert repo is not None
    options: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for lang in repo.languages.keys():
        if lang and ("language", lang) not in seen:
            seen.add(("language", lang))
            options.append({"kind": "language", "detail": lang})
    for dep in repo.dependencies:
        if dep and ("dependency", dep) not in seen:
            seen.add(("dependency", dep))
            options.append({"kind": "dependency", "detail": dep})
    for topic in repo.topics:
        if topic and ("topic", topic) not in seen:
            seen.add(("topic", topic))
            options.append({"kind": "topic", "detail": topic})
    if repo.readme_excerpt:
        for line in repo.readme_excerpt.splitlines():
            clean = line.strip()
            if len(clean) >= 3 and ("readme", clean) not in seen:
                seen.add(("readme", clean))
                options.append({"kind": "readme", "detail": clean[:120]})
                if len([o for o in options if o["kind"] == "readme"]) >= 4:
                    break
    for fpath in repo.file_tree[:15]:
        if fpath and ("file", fpath) not in seen:
            seen.add(("file", fpath))
            options.append({"kind": "file", "detail": fpath})
    return options


def _repo_has_facts(repo: RepoEvidence | None) -> bool:
    if repo is None or repo.fetch_error is not None:
        return False
    return bool(
        repo.languages
        or repo.dependencies
        or repo.topics
        or repo.readme_excerpt
        or repo.file_tree
    )


def _build_repo_facts_payload(project_name: str, repo: RepoEvidence) -> dict:
    return {
        "project_name": project_name,
        "languages": list(repo.languages.keys()),
        "dependencies": list(repo.dependencies),
        "topics": list(repo.topics),
        "readme_excerpt": repo.readme_excerpt,
        "file_tree": list(repo.file_tree),
    }


def _validate_evidence_item(
    ev: ProjectDomainEvidence,
    repo: RepoEvidence,
) -> ProjectDomainEvidence | None:
    detail = (ev.detail or "").strip()
    if not detail:
        return None
    d_low = detail.lower()

    if ev.kind == "language":
        lang_map = {k.strip().lower(): k for k in repo.languages.keys() if k and k.strip()}
        matched = lang_map.get(d_low)
        return ProjectDomainEvidence(kind="language", detail=matched) if matched else None

    if ev.kind == "dependency":
        dep_map = {d.strip().lower(): d for d in repo.dependencies if d and d.strip()}
        matched = dep_map.get(d_low)
        return ProjectDomainEvidence(kind="dependency", detail=matched) if matched else None

    if ev.kind == "topic":
        topic_map = {t.strip().lower(): t for t in repo.topics if t and t.strip()}
        matched = topic_map.get(d_low)
        return ProjectDomainEvidence(kind="topic", detail=matched) if matched else None

    if ev.kind == "file":
        tree_set = {p: p for p in repo.file_tree}
        tree_norm = {p.lstrip("./").lower(): p for p in repo.file_tree}
        if detail in tree_set:
            return ProjectDomainEvidence(kind="file", detail=detail)
        cand = tree_norm.get(detail.lstrip("./").lower())
        return ProjectDomainEvidence(kind="file", detail=cand) if cand else None

    if ev.kind == "readme":
        if not repo.readme_excerpt:
            return None
        cleaned = detail
        if cleaned.lower().startswith("readme:"):
            cleaned = cleaned.split(":", 1)[1].strip()
        if not cleaned:
            return None
        excerpt_lines = {ln.strip().lower() for ln in repo.readme_excerpt.splitlines() if ln.strip()}
        if cleaned.lower() in excerpt_lines:
            return ProjectDomainEvidence(kind="readme", detail=cleaned)
        if len(cleaned) >= 3 and _text_matches_source(cleaned, repo.readme_excerpt):
            return ProjectDomainEvidence(kind="readme", detail=cleaned)
        return None

    return None


def _build_prompt(repo_facts: list[dict]) -> str:
    taxonomy_payload = [
        {
            "slug": d["slug"],
            "name": d["name"],
            "description": d["description"],
        }
        for d in get_selectable_domains()
    ]
    return f"""Tag each project below with up to {MAX_DOMAINS_PER_PROJECT} domain slugs from the fixed taxonomy, using ONLY the provided repository facts.

Return ONLY JSON matching this schema:
{OUTPUT_SCHEMA_DESC}

Rules:
- Choose ONLY domain slugs present in taxonomy[].slug. Never invent new slugs.
- Assign at most {MAX_DOMAINS_PER_PROJECT} domain slugs per project (ordered from primary to secondary). If no domain clearly fits the repository facts, return an empty tags list for that project.
- For each assigned domain tag, cite >= 1 concrete evidence item copied from that project's input:
  - kind "language": exact language string in project.languages
  - kind "dependency": exact dependency string in project.dependencies
  - kind "topic": exact topic string in project.topics
  - kind "file": exact file path in project.file_tree
  - kind "readme": exact phrase/substring present in project.readme_excerpt

Input JSON:
{json.dumps({"taxonomy": taxonomy_payload, "projects": repo_facts}, ensure_ascii=False)}"""


def _validate_tagging_output(
    parsed: _LLMDomainTaggingOutput,
    taggable_map: dict[str, tuple[str, RepoEvidence]],
    model_name: str,
) -> dict[str, ProjectDomainAssignment]:
    valid_slugs = get_selectable_domain_slugs()
    assignments: dict[str, ProjectDomainAssignment] = {}

    for entry in parsed.projects:
        pkey = entry.project_name.strip().lower()
        if pkey not in taggable_map or pkey in assignments:
            continue
        canon_name, repo = taggable_map[pkey]

        validated_tags: list[ProjectDomainTag] = []
        seen_slugs: set[str] = set()
        for raw_tag in entry.tags:
            slug = (raw_tag.domain or "").strip()
            if slug not in valid_slugs or slug in seen_slugs:
                continue

            valid_ev: list[ProjectDomainEvidence] = []
            seen_ev: set[tuple[str, str]] = set()
            for raw_ev in raw_tag.evidence:
                checked = _validate_evidence_item(raw_ev, repo)
                if checked is not None:
                    ev_key = (checked.kind, checked.detail)
                    if ev_key not in seen_ev:
                        seen_ev.add(ev_key)
                        valid_ev.append(checked)

            if not valid_ev:
                continue

            seen_slugs.add(slug)
            validated_tags.append(
                ProjectDomainTag(
                    domain=slug,
                    evidence=valid_ev,
                    source="llm-tagged",
                )
            )
            if len(validated_tags) >= MAX_DOMAINS_PER_PROJECT:
                break

        assignments[pkey] = ProjectDomainAssignment(
            project_name=canon_name,
            matched_repo=repo.full_name,
            domains=[t.domain for t in validated_tags],
            tags=validated_tags,
            source="llm-tagged",
            model=model_name,
            prompt_version=PROMPT_VERSION,
        )

    return assignments


def tag_project_domains(
    resume: ResumeProfile,
    github: GitHubProfile,
) -> DomainTaggingResult:
    repo_map: dict[str, RepoEvidence] = {}
    for repo in github.repos:
        repo_map[repo.full_name.lower()] = repo
        url_key = _parse_github_repo_key(repo.url)
        if url_key:
            repo_map[url_key] = repo

    project_entries: list[tuple[str, RepoEvidence | None]] = []
    taggable_facts: list[dict] = []
    taggable_map: dict[str, tuple[str, RepoEvidence]] = {}

    for proj in resume.projects:
        matched = _match_linked_repo(proj.links, repo_map)
        project_entries.append((proj.name, matched))
        if _repo_has_facts(matched):
            assert matched is not None
            pkey = proj.name.strip().lower()
            if pkey not in taggable_map:
                taggable_map[pkey] = (proj.name, matched)
                taggable_facts.append(_build_repo_facts_payload(proj.name, matched))

    model_name = settings.gemini_model
    llm_calls = 0
    by_proj_key: dict[str, ProjectDomainAssignment] = {}

    if taggable_facts:
        prompt = _build_prompt(taggable_facts)
        llm_calls += 1
        raw = call_llm(prompt, system=SYSTEM_PROMPT, temperature=0)
        parsed: _LLMDomainTaggingOutput | None = None
        try:
            parsed = _LLMDomainTaggingOutput.model_validate_json(_strip_code_fences(raw))
        except (ValidationError, ValueError):
            invalidate_llm_cache(prompt, system=SYSTEM_PROMPT, temperature=0)
            parsed = None

        if parsed is None:
            retry_messages = [
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "Previous response was invalid JSON or violated the schema. Return ONLY valid JSON matching the exact schema.",
                },
            ]
            llm_calls += 1
            retry_raw = call_llm(retry_messages, system=SYSTEM_PROMPT, temperature=0)
            try:
                parsed = _LLMDomainTaggingOutput.model_validate_json(_strip_code_fences(retry_raw))
            except (ValidationError, ValueError):
                invalidate_llm_cache(retry_messages, system=SYSTEM_PROMPT, temperature=0)
                parsed = _LLMDomainTaggingOutput(projects=[])

        by_proj_key = _validate_tagging_output(parsed, taggable_map, model_name)

    final_projects: list[ProjectDomainAssignment] = []
    for pname, matched in project_entries:
        pkey = pname.strip().lower()
        if pkey in by_proj_key:
            final_projects.append(by_proj_key[pkey])
        else:
            final_projects.append(
                ProjectDomainAssignment(
                    project_name=pname,
                    matched_repo=matched.full_name if matched else None,
                    domains=[],
                    tags=[],
                    source="llm-tagged",
                    model=model_name,
                    prompt_version=PROMPT_VERSION,
                )
            )

    return DomainTaggingResult(
        projects=final_projects,
        llm_calls=llm_calls,
        model=model_name,
        prompt_version=PROMPT_VERSION,
    )
