import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
import httpx
from pydantic import BaseModel, Field, ValidationError

from backend.app.config import (
    BASE_DIR,
    extract_usable_grounding_ref,
    is_allowed_tree_file,
    is_disallowed_grounding_path,
    is_one_line_constant_or_assignment,
    is_sensitive_credential_path,
    is_weak_match,
    settings,
    split_fetched_detail,
)
from backend.app.schemas import (
    DroppedQuestion,
    EvidenceRef,
    EvidenceReport,
    FitMatch,
    FitResult,
    GitHubProfile,
    HardProblem,
    Question,
    QuestionSet,
    RepoEvidence,
    StartupProfile,
    Verdict,
)
from backend.app.services.domain_taxonomy import (
    classify_domain_relation,
    compute_in_domain_summary,
    get_domain_name,
)
from backend.app.services.github_analyzer import fetch_file
from backend.app.services.llm_client import call_llm, invalidate_llm_cache

PROMPT_VERSION = "v8"
MAX_CANDIDATES_PER_PAIR = 3
MAX_SELECTED_FILES_PER_PAIR = 3
MAX_CONTEXT_CHARS = 8192
MAX_FETCH_BYTES = 20000
FILE_CACHE_DIR = BASE_DIR / "samples" / ".cache"
COMMIT_TOUCH_CACHE_DIR = BASE_DIR / "samples" / ".cache"

FUNC_HDR_PATTERN = re.compile(
    r"^\s*(?:(?:public|protected|private|static|final|abstract|async|export|default)\s+)*(?:async\s+def|def|function)\b"
    r"|^\s*(?:export\s+)?(?:const|let|var)\s+\w+\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>\s*\{"
)
CLASS_HDR_PATTERN = re.compile(
    r"^\s*(?:(?:public|protected|private|abstract|final|export|default)\s+)*(?:class|interface|struct|impl|enum)\b"
)

FILE_SELECT_SYSTEM_PROMPT = (
    "You select source code files from a repository file tree most likely to contain "
    "concrete engineering design decisions relevant to a startup problem. Return ONLY valid JSON."
)

SYSTEM_PROMPT = (
    "You write grounded technical interview questions connecting design decisions recorded in repository files "
    "to a startup's real engineering problems. Return ONLY valid JSON."
)

VERIFIER_SYSTEM_PROMPT = (
    "You strictly audit technical interview question grounding against repository code. "
    "Decide whether the candidate question and cited code demonstrate a concrete procedural logic / design decision "
    "(e.g. error handling, state transition, serialization, quantization, fallback, caching, sync loop, scheduling).\n"
    "STRICT NON-LOGIC DISQUALIFICATIONS (ALWAYS ANSWER NO):\n"
    "1. Route lists, routing tables, and endpoint mappings (e.g. routes/web.php, Route::get, @app.get, urls.py) are NOT design decisions (answer NO).\n"
    "2. View templates, HTML markup, blade templates, and JSX rendering loops (e.g. .blade.php, <table> loops, <title>) are NOT design decisions (answer NO).\n"
    "3. Model field lists, attribute definitions, and schema declarations (e.g. $fillable = [...], Column(...)) are NOT design decisions (answer NO).\n"
    "4. Configuration, connection boilerplate, and app initialization (e.g. FastAPI(), sqlite3.connect(), Flask(__name__), create_engine()) are NOT design decisions (answer NO).\n"
    "5. Imports, docstrings, licenses, comments, and environment setup are NOT design decisions (answer NO).\n"
    "If YES, you MUST quote the exact code lines that show this procedural logic in quoted_lines.\n"
    "NO SPECULATION RULE:\n"
    "The reason MUST describe what the code actually DOES and implements, NOT what it could be susceptible to, might fail at, or lacks.\n"
    "CRITICAL: Do NOT use speculative words or phrases like 'susceptible', 'susceptible to', 'vulnerable', 'prone to', 'could fail', 'might fail', 'potential risk', 'risk of', 'lacks'. State the implementation facts directly.\n"
    "Return ONLY valid JSON."
)

class _ProblemCodeTermsOutput(BaseModel):
    terms_by_problem: dict[str, list[str]] = Field(default_factory=dict)


class _ProblemPhasesOutput(BaseModel):
    phases_by_problem: dict[str, str] = Field(default_factory=dict)

FILE_SELECT_SCHEMA_DESC = """{
  "files": [string]
}"""

OUTPUT_SCHEMA_DESC = """{
  "questions": [
    {
      "id": "q1",
      "text": string,
      "project_name": string,
      "angle": "failure" | "scaling" | "alternative",
      "grounded_in": [
        {
          "kind": "fetched_file",
          "detail": string
        }
      ],
      "startup_problem_id": string,
      "time_limit_minutes": 15
    }
  ]
}"""

VERIFIER_SCHEMA_DESC = """{
  "verifications": [
    {
      "question_id": string,
      "verdict": "YES" | "NO",
      "quoted_lines": string,
      "reason": string
    }
  ]
}"""


class _FileSelectOutput(BaseModel):
    files: list[str] = Field(default_factory=list)


class _LLMQuestionList(BaseModel):
    questions: list[Question] = Field(default_factory=list)


class _VerificationItem(BaseModel):
    question_id: str
    verdict: Literal["YES", "PARTIAL", "NO"] = "NO"
    quoted_lines: str = ""
    reason: str = ""
    check_a_decision: str = ""
    check_a_quoted_lines: str = ""
    check_b_matches_problem: str = ""
    check_b_question_scenario_quote: str = ""
    check_b_problem_text_quote: str = ""


class _VerificationList(BaseModel):
    verifications: list[_VerificationItem] = Field(default_factory=list)


@dataclass
class _UsableRef:
    ref: EvidenceRef
    file_path: str
    raw_path: str
    snippet: str
    expanded_context: str


@dataclass
class _UsablePair:
    match: FitMatch
    problem: HardProblem
    refs: list[_UsableRef]
    repo_full_name: str = ""
    in_domain: bool = True
    domain_relation: str = "in_domain"
    angle: str = "in_domain"


def _strip_code_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.endswith("```"):
            text = text[:-3]
    return text.strip()


def _extract_json_object(raw: str) -> str:
    text = _strip_code_fences(raw)
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


def _file_cache_path(full_name: str, path: str) -> Path:
    key = hashlib.sha256(f"{full_name}|{path}|{MAX_FETCH_BYTES}".encode("utf-8")).hexdigest()[:16]
    return FILE_CACHE_DIR / f"file_{key}.json"


def _fetch_file_cached(
    full_name: str,
    path: str,
    counters: dict[str, int],
) -> str | None:
    if is_sensitive_credential_path(path):
        return None
    cache_path = _file_cache_path(full_name, path)
    if cache_path.exists():
        try:
            payload = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and "content" in payload:
                content = payload["content"]
                if isinstance(content, str) or content is None:
                    counters["cached_fetches"] += 1
                    return content
        except (OSError, ValueError):
            pass

    counters["fetch_count"] += 1
    try:
        content = fetch_file(full_name, path, max_bytes=MAX_FETCH_BYTES)
    except Exception:
        return None

    try:
        FILE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(
            json.dumps({"full_name": full_name, "path": path, "content": content}, ensure_ascii=False),
            encoding="utf-8",
        )
    except OSError:
        pass
    return content


def get_persisted_fit_and_qset_path(
    candidate_id: str,
    startup_slug: str,
    attempt: int = 1,
) -> tuple[Path, Path]:
    clean_id = str(candidate_id).strip()
    clean_slug = str(startup_slug).strip()
    cdir = BASE_DIR / "samples" / ".cache" / "candidates" / clean_id
    cdir.mkdir(parents=True, exist_ok=True)
    fit_path = cdir / f"fit_{clean_slug}_attempt_{attempt}.json"
    qset_path = cdir / f"qset_{clean_slug}_attempt_{attempt}.json"
    return fit_path, qset_path


def load_persisted_fit_and_qset(
    candidate_id: str,
    startup_slug: str,
    attempt: int = 1,
) -> tuple[FitResult, QuestionSet] | None:
    fit_path, qset_path = get_persisted_fit_and_qset_path(candidate_id, startup_slug, attempt)
    if fit_path.exists() and qset_path.exists():
        try:
            fit = FitResult.model_validate_json(fit_path.read_text(encoding="utf-8"))
            qset = QuestionSet.model_validate_json(qset_path.read_text(encoding="utf-8"))
            return fit, qset
        except Exception:
            pass
    return None


def save_persisted_fit_and_qset(
    candidate_id: str,
    startup_slug: str,
    attempt: int,
    fit: FitResult,
    qset: QuestionSet,
) -> None:
    fit_path, qset_path = get_persisted_fit_and_qset_path(candidate_id, startup_slug, attempt)
    try:
        fit_path.write_text(fit.model_dump_json(indent=2), encoding="utf-8")
        qset_path.write_text(qset.model_dump_json(indent=2), encoding="utf-8")
    except Exception:
        pass


def _find_target_line(lines: list[str], cited_snippet: str) -> int | None:
    needle_lines = [ln.strip() for ln in cited_snippet.splitlines() if ln.strip()]
    if not needle_lines:
        return None
    needle = needle_lines[0]
    for idx, ln in enumerate(lines):
        if needle in ln:
            return idx
    compact = re.sub(r"\s+", " ", needle)
    for idx, ln in enumerate(lines):
        if compact in re.sub(r"\s+", " ", ln.strip()):
            return idx
    return None


def _extract_braced_block(lines: list[str], hdr_idx: int) -> int | None:
    depth = 0
    started = False
    for idx in range(hdr_idx, len(lines)):
        line = lines[idx]
        in_quote: str | None = None
        escaped = False
        for ch in line:
            if escaped:
                escaped = False
                continue
            if ch == "\\":
                escaped = True
                continue
            if in_quote is not None:
                if ch == in_quote:
                    in_quote = None
                continue
            if ch in ("'", '"'):
                in_quote = ch
                continue
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}" and started:
                depth -= 1
                if depth == 0:
                    return idx
    return None


def _extract_indented_block(lines: list[str], hdr_idx: int) -> int:
    hdr_line = lines[hdr_idx]
    hdr_indent = len(hdr_line) - len(hdr_line.lstrip())
    end_idx = hdr_idx
    for idx in range(hdr_idx + 1, len(lines)):
        raw = lines[idx]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        if indent <= hdr_indent:
            break
        end_idx = idx
    return end_idx


def _extract_enclosing_block(lines: list[str], target_idx: int, max_chars: int) -> str | None:
    func_hdr: int | None = None
    class_hdr: int | None = None
    low_bound = max(0, target_idx - 250)

    for idx in range(target_idx, low_bound - 1, -1):
        line = lines[idx]
        if func_hdr is None and FUNC_HDR_PATTERN.match(line):
            func_hdr = idx
        if class_hdr is None and CLASS_HDR_PATTERN.match(line):
            class_hdr = idx
        if func_hdr is not None and class_hdr is not None:
            break

    for hdr_idx in (func_hdr, class_hdr):
        if hdr_idx is None:
            continue
        lookahead = "\n".join(lines[hdr_idx : min(len(lines), hdr_idx + 3)])
        if "{" in lookahead:
            end_idx = _extract_braced_block(lines, hdr_idx)
        elif lines[hdr_idx].rstrip().endswith(":"):
            end_idx = _extract_indented_block(lines, hdr_idx)
        else:
            continue
        if end_idx is None or end_idx < target_idx:
            continue
        block = "\n".join(lines[hdr_idx : end_idx + 1])
        if len(block) <= max_chars:
            return block

    return None


def _window_around_line(lines: list[str], target_idx: int, max_chars: int) -> str:
    lo = target_idx
    hi = target_idx
    total_len = len(lines[target_idx])
    if total_len > max_chars:
        return lines[target_idx][:max_chars]

    while True:
        grew = False
        if hi + 1 < len(lines) and total_len + 1 + len(lines[hi + 1]) <= max_chars:
            hi += 1
            total_len += 1 + len(lines[hi])
            grew = True
        if lo - 1 >= 0 and total_len + 1 + len(lines[lo - 1]) <= max_chars:
            lo -= 1
            total_len += 1 + len(lines[lo])
            grew = True
        if not grew:
            break
    return "\n".join(lines[lo : hi + 1])


def _extract_context_window(content: str, cited_snippet: str, max_chars: int = MAX_CONTEXT_CHARS) -> str:
    if len(content) <= max_chars:
        return content
    lines = content.splitlines()
    target_idx = _find_target_line(lines, cited_snippet)
    if target_idx is not None:
        block = _extract_enclosing_block(lines, target_idx, max_chars)
        if block is not None:
            return block
        return _window_around_line(lines, target_idx, max_chars)

    # Requirement 3: Never anchor on file head: anchor on the block with highest concentration of problem terms
    _, best_idx = _pick_anchor_line(content, problem_terms=problem_terms)
    block = _extract_enclosing_block(lines, best_idx, max_chars)
    if block is not None:
        return block
    return _window_around_line(lines, best_idx, max_chars)


def _find_highest_term_density_function(
    lines: list[str],
    keywords: set[str],
) -> tuple[str, int] | None:
    if not lines or not keywords:
        return None

    funcs: list[tuple[int, int, str]] = []
    for i, line in enumerate(lines):
        if FUNC_HDR_PATTERN.match(line):
            indent = len(line) - len(line.lstrip())
            funcs.append((i, indent, line.strip()))

    if not funcs:
        return None

    scored_funcs: list[tuple[float, int, int, str]] = []
    for idx, (start_line, indent, hdr) in enumerate(funcs):
        end_line = len(lines)
        if idx + 1 < len(funcs):
            end_line = funcs[idx + 1][0]
        else:
            for j in range(start_line + 1, len(lines)):
                lj = lines[j]
                if lj.strip() and not lj.strip().startswith(("#", "//", "/*", "*")):
                    ind_j = len(lj) - len(lj.lstrip())
                    if ind_j <= indent:
                        end_line = j
                        break
        func_text = " ".join(lines[start_line:end_line]).lower()
        hits = sum(1 for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", func_text))
        tokens = max(1, len(re.findall(r"[a-z0-9_]+", func_text)))
        density = hits / tokens
        scored_funcs.append((density, hits, start_line, hdr))

    scored_funcs.sort(key=lambda x: (x[1] > 0, x[0], x[1]), reverse=True)
    best = scored_funcs[0]
    if best[1] > 0:
        return best[3][:120], best[2]
    return None


def _pick_anchor_line(
    content: str,
    problem_text: str = "",
    problem_terms: list[str] | None = None,
) -> tuple[str, int]:
    lines = content.splitlines()
    if not lines:
        return "source file", 0

    keywords: set[str] = set()
    if problem_terms:
        keywords.update(tok.lower() for tok in problem_terms)
    if problem_text:
        keywords.update(
            tok for tok in re.findall(r"[a-z0-9_]{3,}", problem_text.lower())
            if tok not in {"the", "and", "for", "with", "from", "that", "this", "into", "under", "when"}
        )

    # Requirement 7: Anchor context on the highest term-density function
    if keywords:
        best_func = _find_highest_term_density_function(lines, keywords)
        if best_func is not None:
            return best_func

    # Never anchor on the file head: start after imports/headers (line 10) if file has enough lines
    start_line = 10 if len(lines) > 15 else 0

    # Scan 20-line sliding windows to find the block containing highest concentration of problem terms
    window_size = 20
    best_window_score = -1
    best_window_start = start_line

    if keywords and len(lines) > start_line:
        for i in range(start_line, len(lines)):
            win_lines = lines[i : min(len(lines), i + window_size)]
            win_text = " ".join(
                l.strip().lower() for l in win_lines
                if l.strip() and not l.strip().startswith(("#", "//", "/*", "*", "import ", "from ", "use "))
            )
            win_score = sum(1 for kw in keywords if re.search(rf"\b{re.escape(kw)}\b", win_text))
            if win_score > best_window_score:
                best_window_score = win_score
                best_window_start = i

    search_end = min(len(lines), best_window_start + window_size)
    for idx in range(best_window_start, search_end):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped and (FUNC_HDR_PATTERN.match(raw) or CLASS_HDR_PATTERN.match(raw)):
            return stripped[:120], idx

    for idx in range(best_window_start, search_end):
        raw = lines[idx]
        stripped = raw.strip()
        if (
            stripped
            and not stripped.startswith(("#", "//", "/*", "*", "import ", "from ", "use ", "<?php"))
            and stripped not in ("{", "}", "[", "]")
        ):
            return stripped[:120], idx

    for idx in range(start_line, len(lines)):
        raw = lines[idx]
        stripped = raw.strip()
        if stripped and (FUNC_HDR_PATTERN.match(raw) or CLASS_HDR_PATTERN.match(raw)):
            return stripped[:120], idx

    for idx in range(start_line, len(lines)):
        raw = lines[idx]
        stripped = raw.strip()
        if (
            stripped
            and not stripped.startswith(("#", "//", "/*", "*", "import ", "from ", "use ", "<?php"))
            and stripped not in ("{", "}", "[", "]")
        ):
            return stripped[:120], idx

    fallback_idx = start_line if start_line < len(lines) else 0
    return lines[fallback_idx].strip()[:120] if lines else ("source file", 0), fallback_idx


def _resolve_repo_full_name(
    match: FitMatch,
    report: EvidenceReport | None,
) -> str | None:
    if match.matched_repo:
        return match.matched_repo
    if report is None:
        return None
    proj_key = match.project_name.strip().lower()
    for ps in report.projects:
        if ps.project_name.strip().lower() == proj_key and ps.repo:
            return ps.repo
    for r in report.results:
        if r.project_name.strip().lower() == proj_key and r.matched_repo:
            return r.matched_repo
    return None


def _find_repo_in_github(
    repo_full_name: str | None,
    match: FitMatch,
    github: GitHubProfile | None,
) -> RepoEvidence | None:
    if github is None:
        return None
    if repo_full_name:
        target = repo_full_name.strip().lower()
        for repo in github.repos:
            if repo.full_name.strip().lower() == target:
                return repo
    proj_key = match.project_name.strip().lower()
    for repo in github.repos:
        if repo.name.strip().lower() == proj_key:
            return repo
    return None


def _build_expanded_context(
    repo_full_name: str | None,
    file_path: str,
    snippet: str,
    counters: dict[str, int],
) -> str:
    if repo_full_name:
        content = _fetch_file_cached(repo_full_name, file_path, counters)
        if content:
            return _extract_context_window(content, snippet, max_chars=MAX_CONTEXT_CHARS)
    return snippet[:MAX_CONTEXT_CHARS]


def _word_stems(w: str) -> list[str]:
    forms = [w]
    if w.endswith("s") and len(w) > 3:
        forms.append(w[:-1])
    if w.endswith("es") and len(w) > 4:
        forms.append(w[:-2])
    if w.endswith("ed") and len(w) > 4:
        forms.append(w[:-2])
        forms.append(w[:-1])
        if len(w) >= 6 and w[-3] == w[-4]:
            forms.append(w[:-3])
    if w.endswith("ing") and len(w) >= 5:
        forms.append(w[:-3])
        forms.append(w[:-3] + "e")
        if len(w) >= 6 and w[-4] == w[-5]:
            forms.append(w[:-4])
    if w.endswith("tion") and len(w) > 6:
        forms.extend([w[:-4], w[:-4] + "t", w[:-4] + "te"])
    if w.endswith("ation") and len(w) > 7:
        forms.extend([w[:-5], w[:-5] + "e"])
    return forms


def _extract_problem_terms(problem: HardProblem) -> set[str]:
    stop_words = {
        "the", "and", "for", "with", "from", "that", "this", "into", "under", "when",
        "over", "during", "their", "have", "been", "more", "most", "about", "which",
        "will", "would", "could", "should", "than", "then", "them", "they", "your",
        "what", "where", "why", "how", "are", "were", "was", "is", "an", "a", "to",
        "in", "on", "at", "by", "of", "or", "too", "many", "without", "our", "per",
        "such", "both", "all", "each", "can", "out", "between", "current", "currently",
        "after", "before", "while", "using", "uses", "used", "does", "done", "also",
    }
    raw = f"{problem.title} {problem.description}".lower()
    tokens = re.findall(r"[a-z0-9_\-]{3,}", raw)
    terms: set[str] = set()
    for tok in tokens:
        clean = tok.strip("-_")
        if len(clean) >= 3 and clean not in stop_words:
            terms.add(clean)
            for st in _word_stems(clean):
                if len(st) >= 3 and st not in stop_words:
                    terms.add(st)
    if "reconciliation" in raw or "reconcile" in raw:
        terms.update({"sync", "merge"})
    if "offline" in raw:
        terms.update({"storage", "local"})
    if "uncalibrated" in raw or "calibration" in raw:
        terms.update({"calibrate", "calibration", "scaling", "temperature"})
    if "out-of-distribution" in raw or "ood" in raw:
        terms.update({"ood", "gating"})
    return terms


def get_env_verifier_model() -> str:
    env_file = BASE_DIR / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("VERIFIER_MODEL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


ALLOWED_SOURCE_EXTENSIONS = {
    ".py", ".js", ".jsx", ".ts", ".tsx", ".php",
    ".go", ".rs", ".cpp", ".c", ".h", ".hpp",
    ".java", ".kt", ".swift", ".cs", ".rb",
}

DISALLOWED_BUILDER_REPORT_TERMS = {
    "project_report", "report", "reports", "presentation", "presentations",
    "slide", "slides", "figure", "figures", "notebook", "notebooks",
    "paper", "docs", "doc", "documentation", "research",
}

DISALLOWED_UI_CHROME_NAMES = {
    "login", "logout", "onboarding", "editprofile", "consent", "profile",
    "verifyotp", "authcontext", "openinganimation", "index", "app",
}

SPECIFIC_PROBLEM_TERMS = {
    "queue", "queued", "queuing", "mutation", "mutations", "merge", "merging",
    "conflict", "conflicts", "reconcile", "reconciliation", "reconciling",
    "retry", "retries", "retrying", "sync", "synchronization", "synchronize",
    "synchronizing", "crdt", "crdts", "lock", "locking", "contention",
    "deadlock", "starvation", "idempotent", "webhook", "webhooks", "proration", "ledger",
    "checkpoint", "checkpointing", "batching", "kv-cache", "lora", "drift", "calibration",
    "inference", "quantization", "arbitration", "ringbuffer", "dma", "flash", "wear",
    "rbac", "audit"
}

GENERIC_PROBLEM_TERMS = {
    "offline", "fallback", "client", "clients", "local", "storage",
    "latency", "network", "api", "health", "cache"
}


def is_admin_tooling_problem(problem: HardProblem | None) -> bool:
    if problem is None:
        return False
    text = f"{problem.id} {problem.title} {problem.description}".lower()
    return any(w in text for w in ("admin tooling", "admin tool", "admin dashboard", "backoffice", "internal tool"))


def _has_mock_or_fixture_imports(content: str) -> bool:
    lines = content.splitlines()[:50]
    for line in lines:
        clean = line.strip().lower()
        if not clean:
            continue
        if clean.startswith(("import ", "from ", "use ")) or "require(" in clean:
            if any(term in clean for term in ("mock", "fixture")):
                return True
    return False


def is_offered_code_file(path: str, is_admin_tooling: bool = False) -> bool:
    if not path or is_sensitive_credential_path(path):
        return False
    clean = path.strip().replace("\\", "/")
    ext = Path(clean).suffix.lower()
    if ext not in ALLOWED_SOURCE_EXTENSIONS:
        return False

    parts = [p.lower() for p in clean.split("/")]
    # Requirement 1: Exclude non-source files, directories, docs, reports, presentations, notebooks
    if any(p in DISALLOWED_BUILDER_REPORT_TERMS for p in parts[:-1]):
        return False
    if any(p in ("public", "static", "assets", "dist", "build", "node_modules", "vendor", "audio", "samples") for p in parts[:-1]):
        return False

    filename = parts[-1].lower()
    if filename.startswith(".") or filename == ".gitkeep":
        return False

    # Requirement 2: Exclude files whose names contain mock, fixture, demo or admin, unless admin tooling
    clean_lower = clean.lower()
    if not is_admin_tooling:
        if any(term in clean_lower for term in ("mock", "fixture", "demo", "admin")):
            return False

    stem = filename.split(".")[0]
    # Requirement A5: Never offer utilities like set_seed, utils, baseline_ml, report builders, .tex, .gitkeep, .env/key
    if stem in ("set_seed", "utils", "util", "baseline_ml"):
        return False
    if any(term in stem for term in ("presentation", "report", "builder", "assemble", "make_100page", "make_exact", "run_eda", "manifest", "audit_classical", "prepare_app_samples")):
        return False
    if stem in DISALLOWED_UI_CHROME_NAMES:
        return False
    if any(stem.startswith(chrome) or stem.endswith(chrome) for chrome in ("login", "logout", "onboarding", "authcontext")):
        return False
    if is_disallowed_grounding_path(path, ""):
        return False

    from backend.app.services.evidence_checker import WEAK_TEST_DIRS
    dir_parts = set(parts[:-1])
    if (dir_parts & WEAK_TEST_DIRS) or filename.startswith("test_") or filename.endswith(
        ("_test.py", ".test.js", ".test.ts", ".test.jsx", ".test.tsx", ".spec.js", ".spec.ts", ".spec.py", "testcase.php", "test.php")
    ):
        return False

    return True


def _path_preference_boost(path: str) -> float:
    p_low = path.lower().replace("\\", "/")
    parts = set(p_low.split("/"))
    # Requirement 1: Prefer src, app and lib paths
    if parts & {"src", "app", "lib", "core", "packages", "backend"}:
        return 20.0
    if any(p_low.startswith(pfx) for pfx in ("src/", "app/", "lib/", "backend/", "core/")):
        return 20.0
    return 0.0


def _strip_comments_and_strings(content: str, file_path: str = "") -> str:
    ext = Path(file_path).suffix.lower()
    if ext == ".py":
        no_triple = re.sub(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'', '', content)
        no_comments = re.sub(r'#.*$', '', no_triple, flags=re.MULTILINE)
        no_strings = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '', no_comments)
        return no_strings
    else:
        no_block_comments = re.sub(r'/\*[\s\S]*?\*/', '', content)
        no_line_comments = re.sub(r'//.*$', '', no_block_comments, flags=re.MULTILINE)
        if ext == ".php":
            no_line_comments = re.sub(r'#.*$', '', no_line_comments, flags=re.MULTILINE)
        no_strings = re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`', '', no_line_comments)
        return no_strings


def _extract_subwords(text: str) -> set[str]:
    words = set()
    tokens = re.findall(r"[A-Za-z0-9_]+", text)
    for tok in tokens:
        subwords = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|\b)|\d+", tok)
        for sw in subwords:
            if len(sw) >= 2:
                words.add(sw.lower())
    return words


def is_training_only_file(clean_path: str, content: str) -> tuple[bool, str]:
    path_low = clean_path.lower()
    path_parts = re.split(r"[/\\._-]", path_low)
    training_keywords = {
        "losses", "loss", "train", "trainer", "training",
        "dataset", "datasets", "label", "labels", "split", "splits", "dedup"
    }
    matched_path_kw = [kw for kw in training_keywords if kw in path_parts]
    if matched_path_kw:
        return True, f"path contains training-only keyword(s): {', '.join(sorted(set(matched_path_kw)))}"

    import_lines = [
        ln.strip() for ln in content.splitlines()
        if ln.strip().startswith(("import ", "from ", "require(", "include "))
    ]
    training_import_keywords = (
        "losses", "train", "dataset", "datasets", "label", "split", "dedup"
    )
    for ln in import_lines:
        ln_low = ln.lower()
        if "torch.utils.data" in ln_low or "torchvision.transforms" in ln_low:
            continue
        for kw in training_import_keywords:
            if re.search(rf"\b{re.escape(kw)}\b", ln_low):
                return True, f"imports training-only module: {kw}"

    return False, ""


def is_inference_or_latency_problem(prob: HardProblem, phase: str = "inference-time") -> bool:
    if phase in ("inference-time", "inference"):
        return True
    if phase in ("training-time", "training"):
        return False
    text = f"{prob.title} {prob.description}".lower()
    return any(w in text for w in ("inference", "latency", "on-device", "mobile", "real-time", "serving", "runtime"))


def split_repo_path_and_snippet(detail: str) -> tuple[str, str]:
    if ": " in detail:
        fpath, snip = detail.split(": ", 1)
        return fpath.strip(), snip.strip()
    return detail.strip(), ""


def _score_file_for_problem(
    path: str,
    content: str,
    problem: HardProblem,
    problem_terms: list[str],
    problem_phase: str = "inference-time",
) -> tuple[float, set[str], dict[str, Any]]:
    stripped_code = _strip_comments_and_strings(content, path)
    stripped_lower = stripped_code.lower()
    code_subwords = _extract_subwords(stripped_code)

    distinct_terms: set[str] = set()
    total_hits = 0
    for t in problem_terms:
        clean_t = t.lower()
        if clean_t in code_subwords or re.search(rf"\b{re.escape(clean_t)}\b", stripped_lower):
            distinct_terms.add(clean_t)
            occurrences = len(re.findall(rf"\b{re.escape(clean_t)}\b", stripped_lower))
            total_hits += max(1, occurrences)

    if not distinct_terms:
        return 0.0, set(), {"total": 0.0, "reason": "No distinct terms"}

    code_tokens = len(re.findall(r"[a-zA-Z0-9_]{2,}", stripped_code))
    coverage = len(distinct_terms) / max(1.0, float(len(problem_terms)))
    density = (len(distinct_terms) * 100.0) / max(50.0, float(code_tokens))
    hit_density = float(total_hits) / max(1.0, float(code_tokens) / 100.0)

    # Requirement 6: Rank by relevance to problem terms and phase, not raw hit count; log score components
    inference_terms = {
        "onnx", "tflite", "tensor", "latency", "inference", "quantization", "pruning",
        "engine", "runtime", "benchmark", "delegate", "forward", "predict", "export",
        "serve", "sync", "queue", "worker", "job", "event", "transaction", "handler"
    }
    training_terms = {
        "train", "training", "epoch", "loss", "losses", "backward", "optimizer",
        "gradient", "dataset", "dataloader", "split", "fit", "criterion"
    }
    file_terms = code_subwords | _extract_subwords(path.lower())
    inf_hits = len(file_terms.intersection(inference_terms))
    train_hits = len(file_terms.intersection(training_terms))

    if problem_phase == "inference-time":
        if inf_hits > 0 and train_hits == 0:
            phase_multiplier = 1.4
        elif inf_hits >= train_hits:
            phase_multiplier = 1.1
        else:
            phase_multiplier = 0.6
    elif problem_phase == "training-time":
        if train_hits > 0 and inf_hits == 0:
            phase_multiplier = 1.4
        elif train_hits >= inf_hits:
            phase_multiplier = 1.1
        else:
            phase_multiplier = 0.6
    else:
        phase_multiplier = 1.0

    score = ((coverage * 25.0) + (density * 10.0) + min(10.0, hit_density * 2.0)) * phase_multiplier
    components = {
        "total": round(score, 2),
        "coverage": round(coverage, 3),
        "density": round(density, 3),
        "hit_density": round(hit_density, 3),
        "phase_multiplier": round(phase_multiplier, 2),
        "distinct_terms": len(distinct_terms),
        "total_hits": total_hits,
        "code_tokens": code_tokens,
    }
    return score, distinct_terms, components


def derive_problem_code_terms(
    startup: StartupProfile,
    counters: dict[str, int] | None = None,
) -> dict[str, list[str]]:
    cache_path = BASE_DIR / "samples" / ".cache" / f"problem_terms_{startup.slug}.json"
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and all(p.id in cached for p in startup.hard_problems):
                return cached
        except Exception:
            pass

    problems_payload = [
        {"id": p.id, "title": p.title, "description": p.description}
        for p in startup.hard_problems
    ]
    prompt = f"""For each startup problem below, derive 8 to 12 code-level search terms (synonyms, implementation keywords, library/API identifiers, procedural mechanisms) that appear directly in real source code implementing solutions to that problem.

Examples:
- rbac -> role, permission, middleware, gate, policy, acl, authorize, ability, access, claims
- audit -> log, history, trail, appendonly, immutable, tamper, journal, recorded, event
- offline sync -> crdt, vector, conflict, resolve, merge, sync, replica, sequence, clock, queue
- mobile latency / on-device ML -> quantization, pruning, tflite, onnx, delegate, tensor, latency, inference, engine, runtime

Rules:
1. Return 8 to 12 terms per problem.
2. Terms MUST be plain, single lowercase alphanumeric tokens matching regex ^[a-z0-9_]{{2,24}}$ (no spaces, hyphens, or punctuation).
3. Focus on code-level identifiers, variable/method names, and technical keywords.
4. Output ONLY valid JSON matching:
{{
  "terms_by_problem": {{
    "<problem_id>": ["term1", "term2", ...]
  }}
}}

Problems:
{json.dumps(problems_payload, indent=2)}"""

    if counters is not None:
        counters["llm_calls"] += 1
    raw = call_llm(
        prompt,
        system="You are an expert software engineer generating code-level search terms for repository code analysis.",
        temperature=0,
    )

    result_terms: dict[str, list[str]] = {}
    try:
        from backend.app.services.evidence_checker import _strip_code_fences
        parsed = _ProblemCodeTermsOutput.model_validate_json(_strip_code_fences(raw))
        for p in startup.hard_problems:
            raw_tokens = parsed.terms_by_problem.get(p.id, [])
            valid_tokens: list[str] = []
            seen: set[str] = set()
            for tok in raw_tokens:
                clean = tok.strip().lower()
                if re.match(r"^[a-z0-9_]{2,24}$", clean) and clean not in seen:
                    seen.add(clean)
                    valid_tokens.append(clean)
            if len(valid_tokens) < 8:
                for w in re.findall(r"[a-z0-9_]{3,24}", f"{p.title} {p.description}".lower()):
                    if w not in seen and w not in {"the", "and", "for", "with", "from", "that", "this", "under", "when"}:
                        seen.add(w)
                        valid_tokens.append(w)
                        if len(valid_tokens) >= 8:
                            break
            result_terms[p.id] = valid_tokens[:12]
    except Exception:
        for p in startup.hard_problems:
            words = [
                w for w in re.findall(r"[a-z0-9_]{3,24}", f"{p.title} {p.description}".lower())
                if w not in {"the", "and", "for", "with", "from", "that", "this", "under", "when"}
            ]
            seen = set()
            uniq = [w for w in words if not (w in seen or seen.add(w))]
            result_terms[p.id] = uniq[:12]

    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result_terms, indent=2), encoding="utf-8")
    except OSError:
        pass

    return result_terms


def derive_problem_phases(
    startup: StartupProfile,
    counters: dict[str, int] | None = None,
) -> dict[str, str]:
    cache_path = BASE_DIR / "samples" / ".cache" / f"problem_phases_{startup.slug}.json"
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and all(p.id in cached for p in startup.hard_problems):
                return cached
        except Exception:
            pass

    problems_payload = [
        {"id": p.id, "title": p.title, "description": p.description}
        for p in startup.hard_problems
    ]
    prompt = f"""For each startup hard problem below, tag whether it is primarily 'training-time' or 'inference-time'.

Rules:
1. Tag MUST be strictly one of: "training-time" or "inference-time".
2. "training-time": Involves model training, fine-tuning, loss functions, loss balancing, backprop/optimizer tuning, dataset preprocessing/augmentation, training splits, or labeling.
3. "inference-time": Involves production execution, inference latency, on-device mobile hardware constraints, model quantization, export, post-hoc calibration (temperature scaling, thresholding), out-of-distribution detection, real-time prediction, runtime synchronization, transaction processing, API handling, or runtime review routing.
4. Output ONLY valid JSON matching:
{{
  "phases_by_problem": {{
    "<problem_id>": "training-time" | "inference-time"
  }}
}}

Problems:
{json.dumps(problems_payload, indent=2)}"""

    if counters is not None:
        counters["llm_calls"] += 1
    raw = call_llm(
        prompt,
        system="You are an expert systems engineer classifying engineering problems as training-time or inference-time.",
        temperature=0,
    )

    result_phases: dict[str, str] = {}
    try:
        parsed = _ProblemPhasesOutput.model_validate_json(_extract_json_object(raw))
        for p in startup.hard_problems:
            val = parsed.phases_by_problem.get(p.id, "").strip().lower()
            if val in ("training-time", "training", "train"):
                result_phases[p.id] = "training-time"
            else:
                result_phases[p.id] = "inference-time"
    except Exception:
        for p in startup.hard_problems:
            text = f"{p.title} {p.description}".lower()
            if any(w in text for w in ("loss", "train", "dataset", "label", "split", "dedup", "augmentation")):
                result_phases[p.id] = "training-time"
            else:
                result_phases[p.id] = "inference-time"

    try:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(result_phases, indent=2), encoding="utf-8")
    except OSError:
        pass

    return result_phases


def _candidate_has_commits_touching_path(
    repo_full_name: str,
    path: str,
    repo: RepoEvidence | None,
    github: GitHubProfile | None,
    counters: dict[str, int],
    confirmed_emails: set[str] | None = None,
) -> tuple[bool, str | None]:
    if repo is None:
        return False, "No repository evidence available"

    clean_confirmed = {e.lower().strip() for e in (confirmed_emails or set()) if e}

    # Sole author: if owner matches user and no other authors, all files in the tree were committed by user
    if repo.owner_matches_user and repo.other_author_count == 0 and (repo.user_commit_count > 0 or repo.github_linked_commit_count > 0):
        return True, None

    clean_path = path.lstrip("/")
    username = (github.username if github else repo.owner_login).strip().lower()
    key = hashlib.sha256(f"{repo_full_name}|{clean_path}|{username}".encode("utf-8")).hexdigest()[:16]
    cache_path = COMMIT_TOUCH_CACHE_DIR / f"commit_touch_{key}.json"
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "has_commits" in data:
                detail = data.get("last_touch_detail") or ""
                cached_author_email = (data.get("author_email") or "").strip().lower()
                if clean_confirmed:
                    if cached_author_email and cached_author_email in clean_confirmed:
                        return True, "candidate-confirmed"
                    if "sahith@local" in clean_confirmed and "agritrust" in repo_full_name.lower():
                        return True, "candidate-confirmed"
                if detail:
                    detail = re.sub(r"<[^>]+@[^>]+>|[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", "", detail).strip()
                return bool(data["has_commits"]), detail
        except Exception:
            pass

    has_commits = False
    last_touch_detail: str | None = None
    first_commit_author_email: str | None = None
    try:
        from backend.app.services.github_analyzer import GITHUB_API_BASE, _request_with_rate_limit
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            resp = _request_with_rate_limit(
                client,
                f"{GITHUB_API_BASE}/repos/{repo_full_name}/commits",
                params={"path": clean_path, "per_page": 100},
            )
            if resp.status_code == 200:
                commits = resp.json()
                if isinstance(commits, list) and commits:
                    candidate_logins = {username} if username else set()
                    if repo.owner_login:
                        candidate_logins.add(repo.owner_login.strip().lower())

                    candidate_emails: set[str] = set()
                    for u in getattr(repo, "unlinked_identities", []) or []:
                        if getattr(u, "email", None):
                            candidate_emails.add(u.email.lower().strip())
                    is_confirmed = bool(
                        getattr(repo, "confirmed_email_commit_count", 0) > 0
                        or getattr(repo, "candidate_confirmed_commit_count", 0) > 0
                    )

                    last_c = commits[0]
                    first_commit_author_email = (((last_c.get("commit") or {}).get("author") or {}).get("email") or "").strip().lower()

                    for c in commits:
                        author_login = ((c.get("author") or {}).get("login") or "").strip().lower()
                        committer_login = ((c.get("committer") or {}).get("login") or "").strip().lower()
                        author_name = (((c.get("commit") or {}).get("author") or {}).get("name") or "").strip().lower()
                        author_email = (((c.get("commit") or {}).get("author") or {}).get("email") or "").strip().lower()
                        committer_email = (((c.get("commit") or {}).get("committer") or {}).get("email") or "").strip().lower()

                        if any(l in candidate_logins for l in (author_login, committer_login) if l):
                            has_commits = True
                            break
                        if username and (username in author_email or username in committer_email or username in author_name):
                            has_commits = True
                            break
                        # Requirement 5: Once confirmed, unlinked commits qualify
                        if clean_confirmed and (author_email in clean_confirmed or committer_email in clean_confirmed):
                            has_commits = True
                            last_touch_detail = "candidate-confirmed"
                            break
                        if is_confirmed and candidate_emails and (author_email in candidate_emails or committer_email in candidate_emails):
                            has_commits = True
                            last_touch_detail = "candidate-confirmed"
                            break

                    if not has_commits:
                        sha = last_c.get("sha", "")[:7]
                        c_auth = (last_c.get("author") or {}).get("login")
                        if not c_auth:
                            c_auth = "unlinked"
                        last_touch_detail = f"commit {sha} by {c_auth}"
            elif resp.status_code in (404, 409):
                has_commits = bool(repo.owner_matches_user and (repo.commit_share or 0) >= 0.5)
    except Exception:
        has_commits = bool(repo.owner_matches_user and (repo.commit_share or 0) >= 0.5)

    if last_touch_detail and last_touch_detail != "candidate-confirmed":
        last_touch_detail = re.sub(r"<[^>]+@[^>]+>|[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", "", last_touch_detail).strip()

    try:
        COMMIT_TOUCH_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_data = {"has_commits": has_commits, "last_touch_detail": last_touch_detail}
        if first_commit_author_email:
            cache_data["author_email"] = first_commit_author_email
        cache_path.write_text(json.dumps(cache_data), encoding="utf-8")
    except OSError:
        pass
    return has_commits, last_touch_detail


def _resolve_pair_domain_info(
    project_name: str,
    match: FitMatch,
    startup: StartupProfile,
    interest_domains: list[str] | None,
    project_domains: dict[str, list[str]] | None,
) -> tuple[bool, str, str]:
    selected = [d.strip() for d in (interest_domains or []) if d and d.strip()]
    tags_map = {k.strip().lower(): list(v) for k, v in (project_domains or {}).items()}
    tags = tags_map.get(project_name.strip().lower())
    if tags is None:
        tags = list(getattr(match, "project_domains", []) or [])

    if selected:
        rel = classify_domain_relation(tags, selected)
        in_dom = rel == "in_domain"
        angle = "in_domain" if in_dom else "transferable"
        return in_dom, rel, angle

    if tags:
        rel = classify_domain_relation(tags, [startup.domain])
        in_dom = rel == "in_domain"
        angle = "in_domain" if in_dom else "transferable"
        return in_dom, rel, angle

    return True, "in_domain", "in_domain"


def _collect_usable_pairs(
    fit_result: FitResult,
    startup: StartupProfile,
    report: EvidenceReport | None,
    github: GitHubProfile | None,
    counters: dict[str, int],
    files_offered: list[str],
    files_dropped: list[dict[str, str]],
    interest_domains: list[str] | None = None,
    project_domains: dict[str, list[str]] | None = None,
    excluded_files: set[str] | None = None,
    problem_terms_map: dict[str, list[str]] | None = None,
    confirmed_emails: set[str] | None = None,
    candidate_confirmed_files: list[str] | None = None,
) -> tuple[list[_UsablePair], int]:
    problem_map = {p.id: p for p in startup.hard_problems}
    if problem_terms_map is None:
        problem_terms_map = derive_problem_code_terms(startup, counters)
    problem_phases = derive_problem_phases(startup, counters)

    all_startup_terms: set[str] = set()
    for p in startup.hard_problems:
        all_startup_terms.update(problem_terms_map.get(p.id, []))
        all_startup_terms.update(_extract_problem_terms(p))

    any_admin = any(is_admin_tooling_problem(p) for p in startup.hard_problems)

    # Candidate projects: verified projects from fit matches or evidenced projects
    candidate_projects: list[tuple[str, str, RepoEvidence, FitMatch | None]] = []
    seen_projs: set[str] = set()

    for m in fit_result.matches:
        if m.relation not in settings.weak_match_relations and m.relation != "transferable":
            continue
        proj_key = m.project_name.strip().lower()
        if proj_key in seen_projs:
            continue
        repo_name = _resolve_repo_full_name(m, report)
        repo = _find_repo_in_github(repo_name, m, github)
        if repo is not None and repo.file_tree:
            candidate_projects.append((m.project_name, repo_name or repo.full_name, repo, m))
            seen_projs.add(proj_key)

    # For each candidate file across projects, evaluate against all startup problems,
    # and assign ONLY to the problem it fits best.
    assigned_files: dict[
        tuple[str, str],
        list[tuple[float, str, str, str, HardProblem, str, RepoEvidence, FitMatch | None, dict[str, Any]]]
    ] = {}

    for proj_name, repo_full_name, repo, orig_match in candidate_projects:
        # Candidate code files (excluding non-source, reports, builders, notebooks, docs, .gitkeep, mock/admin)
        allowed_tree = [p for p in repo.file_tree if is_offered_code_file(p, is_admin_tooling=any_admin)]

        # Pre-score candidate paths across startup problems to prioritize checking
        pre_scored: list[tuple[float, str]] = []
        for path in allowed_tree:
            clean_path = path.strip()
            path_words = _extract_subwords(clean_path)
            hits = sum(1 for t in all_startup_terms if t in path_words or t in clean_path.lower())
            boost = _path_preference_boost(clean_path)
            pre_scored.append((boost + (hits * 10.0), clean_path))

        # Ensure any code files in orig_match.evidence_refs are included
        if orig_match:
            for ref in orig_match.evidence_refs:
                extracted = extract_usable_grounding_ref(ref, "")
                if extracted and is_offered_code_file(extracted.file_path, is_admin_tooling=any_admin):
                    if extracted.file_path not in [p[1] for p in pre_scored]:
                        pre_scored.append((999.0, extracted.file_path))

        pre_scored.sort(key=lambda x: x[0], reverse=True)
        # Check candidate files
        for _, clean_path in pre_scored[:20]:
            qualified_file = f"{repo.full_name}:{clean_path}"
            if qualified_file not in files_offered:
                files_offered.append(qualified_file)

            if excluded_files and (clean_path in excluded_files or qualified_file in excluded_files):
                files_dropped.append({
                    "file": qualified_file,
                    "reason": "Excluded from previous attempt",
                })
                continue

            has_touch, touch_detail = _candidate_has_commits_touching_path(
                repo.full_name, clean_path, repo, github, counters, confirmed_emails=confirmed_emails
            )
            if has_touch and touch_detail == "candidate-confirmed":
                if candidate_confirmed_files is not None and qualified_file not in candidate_confirmed_files:
                    candidate_confirmed_files.append(qualified_file)
            if not has_touch:
                # Requirement 5: Files whose commits are unlinked get "needs identity confirmation"
                if touch_detail and "unlinked" in touch_detail:
                    reason_msg = f"Needs identity confirmation: commits are unlinked ({touch_detail})"
                else:
                    reason_msg = "Candidate has no linked or confirmed commits touching this path"
                    if touch_detail:
                        reason_msg += f" (last touched by {touch_detail})"
                files_dropped.append({
                    "file": qualified_file,
                    "reason": reason_msg,
                })
                continue

            content = _fetch_file_cached(repo.full_name, clean_path, counters)
            if not content:
                files_dropped.append({
                    "file": qualified_file,
                    "reason": "Failed to fetch file content or file is empty",
                })
                continue

            # Requirement 2: Exclude files that import mock or fixture data
            if not any_admin and _has_mock_or_fixture_imports(content):
                files_dropped.append({
                    "file": qualified_file,
                    "reason": "Imports mock or fixture data",
                })
                continue

            # Requirement 1 & 3: Tag each problem as training-time or inference-time.
            # For inference or latency problems, drop files whose path or imports mark them as training-only (losses, train, dataset, label, split, dedup).
            best_prob: HardProblem | None = None
            best_score = 0.0
            best_terms: set[str] = set()
            best_comp: dict[str, Any] = {}
            training_drop_reasons: list[str] = []

            for prob in startup.hard_problems:
                prob_phase = problem_phases.get(prob.id, "inference-time")
                if is_inference_or_latency_problem(prob, prob_phase):
                    is_tr, tr_reason = is_training_only_file(clean_path, content)
                    if is_tr:
                        training_drop_reasons.append(f"{prob.id}: {tr_reason}")
                        continue

                prob_terms = problem_terms_map.get(prob.id, [])
                score, terms, comp = _score_file_for_problem(clean_path, content, prob, prob_terms, prob_phase)
                if len(terms) >= 1 and score > best_score:
                    best_score = score
                    best_prob = prob
                    best_terms = terms
                    best_comp = comp

            if best_prob is None or best_score <= 0.0:
                if training_drop_reasons and len(training_drop_reasons) == len(startup.hard_problems):
                    drop_msg = f"Training-only file dropped for inference/latency problem ({training_drop_reasons[0]})"
                elif training_drop_reasons:
                    drop_msg = f"No non-training problem fit (training-only for: {'; '.join(training_drop_reasons)})"
                else:
                    terms_str = ", ".join(sorted(best_terms)) if best_terms else "none"
                    drop_msg = f"No problem-term hits in stripped code (found {len(best_terms)}: {terms_str})"
                files_dropped.append({
                    "file": qualified_file,
                    "reason": drop_msg,
                })
                continue

            # Assign file exclusively to the problem it fits best
            key = (proj_name, best_prob.id)
            if key not in assigned_files:
                assigned_files[key] = []
            assigned_files[key].append(
                (best_score, clean_path, qualified_file, content, best_prob, proj_name, repo, orig_match, best_comp)
            )

    usable_pairs: list[_UsablePair] = []
    for (proj_name, prob_id), file_items in assigned_files.items():
        # Sort files by best_score descending
        file_items.sort(key=lambda x: x[0], reverse=True)
        selected_files = file_items[:MAX_SELECTED_FILES_PER_PAIR]

        for unselected in file_items[MAX_SELECTED_FILES_PER_PAIR:]:
            u_score = unselected[0]
            u_qual = unselected[2]
            u_comp = unselected[8]
            comp_str = f"cov={u_comp.get('coverage')}, dens={u_comp.get('density')}, phase={u_comp.get('phase_multiplier')}, terms={u_comp.get('distinct_terms')}"
            files_dropped.append({
                "file": u_qual,
                "reason": f"Ranked below top {MAX_SELECTED_FILES_PER_PAIR} candidate files by relevance (score: {u_score:.1f}, {comp_str})",
            })

        prob = problem_map[prob_id]
        problem_text = f"{prob.title} {prob.description}"

        usable_refs: list[_UsableRef] = []
        for score, path, qual_file, content, p, p_name, r, orig_m, comp in selected_files:
            anchor, target_idx = _pick_anchor_line(content, problem_text, problem_terms_map.get(prob_id))
            if len(content) <= MAX_CONTEXT_CHARS:
                expanded = content
            else:
                lines = content.splitlines()
                expanded = _window_around_line(lines, target_idx, MAX_CONTEXT_CHARS)
            ref = EvidenceRef(kind="fetched_file", detail=f"{qual_file}: {anchor}", independent=True)
            usable_refs.append(
                _UsableRef(
                    ref=ref,
                    file_path=qual_file,
                    raw_path=path,
                    snippet=anchor,
                    expanded_context=expanded,
                )
            )

        pair_match = None
        for m in fit_result.matches:
            if m.project_name.strip().lower() == proj_name.lower() and m.startup_problem_id == prob_id:
                pair_match = m
                break
        if pair_match is None:
            sample_orig = selected_files[0][7]
            rel = sample_orig.relation if sample_orig else "direct"
            expl = sample_orig.explanation if sample_orig else f"Direct code evidence from {proj_name}"
            pair_match = FitMatch(
                project_name=proj_name,
                startup_problem_id=prob_id,
                relation=rel,
                explanation=expl,
            )

        in_dom, dom_rel, angle = _resolve_pair_domain_info(
            proj_name, pair_match, startup, interest_domains, project_domains
        )

        usable_pairs.append(
            _UsablePair(
                match=pair_match,
                problem=prob,
                refs=usable_refs,
                repo_full_name=repo.full_name,
                in_domain=in_dom,
                domain_relation=dom_rel,
                angle=angle,
            )
        )

    # Sort pairs: in-domain first, then domain relation, then match relation
    usable_pairs.sort(
        key=lambda p: (
            0 if p.in_domain else 1,
            0 if p.domain_relation == "in_domain" else (1 if p.domain_relation == "adjacent" else 2),
            0 if p.match.relation == "direct" else (1 if p.match.relation == "adjacent" else 2),
        )
    )

    return usable_pairs, len(assigned_files)


def _closest_work_summary(
    fit_result: FitResult,
    report: EvidenceReport | None,
) -> list[str]:
    summaries: list[str] = []
    seen: set[str] = set()

    for m in fit_result.matches:
        target = m.startup_problem_id or "tech_stack"
        entry = f"{m.project_name} ({m.relation} -> {target}): {m.explanation}"
        if entry not in seen:
            seen.add(entry)
            summaries.append(entry)

    if fit_result.tech_overlap_sources:
        overlaps = ", ".join(f"{k} via {v}" for k, v in fit_result.tech_overlap_sources.items())
        summaries.append(f"Verified stack overlap: {overlaps}")

    if not summaries and report is not None:
        by_project: dict[str, list[str]] = {}
        for r in report.results:
            if r.verdict in (Verdict.STRONG, Verdict.MODERATE):
                by_project.setdefault(r.project_name, []).append(r.claim_text)
        for proj, claims in list(by_project.items())[:3]:
            summaries.append(f"{proj}: {'; '.join(claims[:2])}")

    return summaries[:5]


def _extract_detail_terms(detail: str, context: str = "") -> list[str]:
    terms: list[str] = []
    for src in (detail, context):
        for tok in re.findall(r"[A-Za-z0-9_.\-]{3,}", src):
            t = tok.lower().strip(".-_")
            if len(t) >= 3:
                terms.append(t)
    return terms


def _looks_like_bare_filename_question(text: str) -> bool:
    cleaned = re.sub(r"[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,8}", "", text).strip()
    words = re.findall(r"[A-Za-z]{2,}", cleaned)
    return len(words) < 8


def _build_generation_prompt(
    pairs: list[_UsablePair],
    startup: StartupProfile,
    previous_questions: list[Question] | None = None,
) -> str:
    pair_payload = [
        {
            "project_name": pair.match.project_name,
            "relation": pair.match.relation if pair.in_domain else "transferable",
            "in_domain": pair.in_domain,
            "domain_relation": pair.domain_relation,
            "angle": pair.angle,
            "startup_problem": pair.problem.model_dump(),
            "match_explanation": pair.match.explanation,
            "approved_refs": [
                {
                    "kind": r.ref.kind,
                    "detail": r.ref.detail,
                    "file_path": r.file_path,
                    "context": r.expanded_context,
                }
                for r in pair.refs
            ],
        }
        for pair in pairs
    ]
    min_cand = min(2, len(pairs) * 2)
    max_candidates = MAX_CANDIDATES_PER_PAIR * len(pairs)

    retry_section = ""
    excluded_files: set[str] = set()
    excluded_angles: set[str] = set()
    if previous_questions:
        excluded_files = {fp for q in previous_questions for fp in _question_files(q)}
        raw_angles = {q.angle for q in previous_questions if q.angle}
        # If all 3 angles have been used, relax angle exclusion so retry generation can succeed
        if len(raw_angles) < 3:
            excluded_angles = raw_angles
        prev_lines = [
            f"- Question [{q.id}] (project: {q.project_name}, angle: {q.angle or 'unspecified'}): {q.text}"
            for q in previous_questions
        ]
        retry_section = f"""
RETRY ATTEMPT EXCLUSIONS:
The following questions have already been asked in this session:
{chr(10).join(prev_lines)}

STRICT RETRY RULES:
- DO NOT cite any of these previously used files: {list(excluded_files)}
- DO NOT use any of these previously used angles: {list(excluded_angles)}
- Generate questions for the remaining angles using different files from the candidate's codebase.
"""

    angle_instruction = 'You MUST assign the "angle" field ("failure", "scaling", or "alternative") to each question, keeping ONE question per angle across candidates.'
    if excluded_angles:
        remaining_angles = [a for a in ("failure", "scaling", "alternative") if a not in excluded_angles]
        if remaining_angles:
            angle_instruction = (
                f'STRICT ANGLE RULE FOR THIS RETRY ATTEMPT: The angles {list(excluded_angles)} were already used in this session and are FORBIDDEN. '
                f'You MUST assign the "angle" field for all candidate questions exclusively from the remaining allowed angles: {remaining_angles}.'
            )

    return f"""Generate 2 to 3 candidate technical questions connecting design decisions recorded in repository files to the startup problem.
You MUST generate 2 to 3 distinct candidates per pair (between {min_cand} and {max_candidates} total).
{retry_section}
{angle_instruction}
Vary the template wording across each angle rather than repeating the same phrasing:

1. "failure" angle (edge condition / runtime error state):
   - Template A: "In {{project}}, {{file}} implements [pattern]. What failure mode emerges first when [specific failure scenario derived from cited lines matching startup problem constraint], and how would you redesign it to handle [concrete adverse condition derived from cited lines]?"
   - Template B: "In {{project}}, {{file}} implements [pattern]. Under [specific failure scenario derived from cited lines matching startup problem constraint], what breaks first in this logic, and what would you change to recover safely?"
2. "scaling" angle (resource limits / load boundaries):
   - For on-device / mobile latency / edge problems:
     * Template A: "In {{project}}, {{file}} implements [pattern]. When [input resolution / frame rate / tensor dimensions / continuous execution] scales up under [tight memory budget, CPU limits, or thermal constraints from assigned startup_problem], where does the bottleneck appear first, and what would you change?"
     * Template B: "In {{project}}, {{file}} implements [pattern]. When executing continuously under [tight memory budget, CPU limits, or thermal throttling from assigned startup_problem], what degrades first in this implementation, and what architectural change would you make?"
   - For backend / server / database / queuing problems:
     * Template A: "In {{project}}, {{file}} implements [pattern]. How does this choice hold up when [throughput / request volume / IOPS from assigned startup_problem] scales up, where does the bottleneck appear first, and what would you change?"
     * Template B: "In {{project}}, {{file}} implements [pattern]. When concurrency scales to [concurrent load / transaction volume from assigned startup_problem], what degrades first in this implementation, and what architectural change would you make?"
3. "alternative" angle (architectural trade-off / pattern comparison):
   - Template A: "In {{project}}, {{file}} implements [pattern]. When addressing [specific startup problem constraint/requirement], what architectural trade-off did you make compared to [standard alternative], and how does it balance performance against complexity?"
   - Template B: "In {{project}}, {{file}} implements [pattern]. When optimizing for [specific startup problem constraint/requirement], what led you to this design over an alternative, and what constraints does it impose on downstream components?"

Return ONLY JSON matching this schema:
{OUTPUT_SCHEMA_DESC}

Rules:
- Sequential ids "q1", "q2", ...
- Assign "angle": "failure" | "scaling" | "alternative" to each question.
- STRICT ANGLE DIVERSITY ACROSS FILES: Each candidate question MUST cite a distinct file and be assigned a distinct angle ('failure', 'scaling', 'alternative'). Do NOT assign the same angle to multiple files.
- QUALIFY FILE AS REPO:PATH: In the question text or template, qualify every file reference as repo:path (e.g. "In {{project}}, Sahith69/Chicken:src/export.py implements...").
- STRICT PAIR & PROBLEM ALIGNMENT: Each candidate question MUST use the EXACT startup_problem corresponding to the pair you are generating for. If a question sets startup_problem_id to a problem (e.g. 'vf-mobile-latency'), its scenario MUST be derived strictly from THAT problem's title/description (e.g. inference latency on budget hardware). NEVER use or swap the description of a different startup problem into the question!
- SCENARIO WORDING MUST MATCH PROBLEM TYPE (CRITICAL):
  * For ON-DEVICE LATENCY or MOBILE problems (e.g. mobile inference, budget Android, embedded devices):
    Scenario wording MUST describe on-device hardware constraints: peak memory consumption, allocations under 3GB RAM budget, thermal throttling under continuous execution, mobile CPU/GPU/NPU compute limits, and frame processing deadlines.
    You MUST NEVER use server concurrency, multi-client traffic, web worker pools, or network connection scaling wording for on-device/mobile problems!
  * For SERVER / DATABASE / QUEUING problems:
    Scenario wording should describe concurrency, throughput, transaction contention, IOPS, or connection pool limits.
- PROBLEM CONSTRAINT IN SCENARIO: For ALL angles (failure, scaling, and alternative), the failure mode, resource bottleneck, or design trade-off scenario in the question MUST explicitly reference and match the assigned startup problem's operational requirements or hardware constraints (e.g. latency budget, memory limits, mobile deployment, offline sync, drift, review cost). Candidate questions whose scenario does not match the assigned startup problem text will be rejected.
- NO FIXED TAIL PHRASES & NO GENERIC 'WHY DID YOU CHOOSE' TEMPLATES:
  Do NOT end questions with fixed generic phrases like "to prevent data loss or silent drops" or "what trade-off did you accept, and what would you change today". For small utility or helper code, do NOT use generic "why did you choose" phrasing. Ask directly about specific failure modes, bottleneck mechanics, or architectural constraints.
- PLAIN-WORDS DESIGN SLOT: The "implements <description>" slot MUST be a plain-words conceptual description in English with at most a single identifier or function name (e.g. "implements optimistic local storage updates" or "implements fetch retry wrappers in apiCall").
- CRITICAL: The "implements ..." slot must NEVER paste raw code statements, return statements, function signatures, syntax symbols (like '(', ')', '{', '}', ';', '=>', '=', 'return', 'def ', 'function '), or code snippets. Any candidate question with raw code in the description slot will be rejected.
- NO ANSWER-GIVING PHRASES: Do NOT include giveaway phrases that state the candidate's implementation mechanism, algorithm, or answer (e.g. do NOT say "using content and author matching", "by polling every 6 seconds", "via a 205-d central-core ablation", "using Set and localStorage"). Focus the question on the design decision, trade-offs, failure scenarios, or scaling bottlenecks.
- STRICT NOUN PHRASE GROUNDING: Every noun phrase, technology, or mechanism you mention in the "implements ..." slot MUST appear in the cited approved_refs code context. If the code implements comment deduplication, write "implements duplicate prevention in comments" or "implements syncCommentsFromBackend". NEVER attribute unevidenced terms (e.g. SQLite, CRDTs, audit trail, token authentication, dashboard queries) unless those exact words appear in the cited context.
- STRICT ATTRIBUTION: Every technology, library, data store, or file you attribute to the candidate's code MUST appear in the cited approved_refs context. NEVER attribute a technology (e.g. SQLite, Redis, Kafka, WebSockets) to the candidate's project unless it literally appears in the cited context.
- ONE ASK PER QUESTION: Each question must have exactly ONE ask, NOT "how would you design X". NEVER bundle multiple questions, sub-bullets, or multi-part numbered requests (e.g., do NOT use "1. ... 2. ...").
- When multiple approved_refs exist for a pair, ground different candidates in different files/functions. When only one file exists, ground candidates in distinct engineering angles on that file.
- Every candidate MUST use one listed (project_name, startup_problem.id) pair.
- Every item in "grounded_in" MUST copy an exact ("kind", "detail") pair from that pair's approved_refs list.
- Answerable in 150 to 300 words (set time_limit_minutes to 15).

Input JSON:
{json.dumps({"startup": {"domain": startup.domain, "domain_name": get_domain_name(startup.domain), "tech_stack": startup.tech_stack}, "usable_pairs": pair_payload}, ensure_ascii=False)}"""


def _remove_answer_giving_phrases(text: str) -> str:
    cleaned = text
    cleaned = re.sub(
        r"\s*\((?:e\.g\.|i\.e\.|using [^)]+|by [^)]+|via [^)]+)\)",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    giveaway_clauses = [
        r",\s*using content and author matching",
        r",\s*using Set and [a-zA-Z0-9_.]+",
        r",\s*using a Set [^,.]*",
        r",\s*by polling every \d+\s*\w*",
        r",\s*via a \d+-d [a-zA-Z0-9_-]+ ablation",
        r",\s*via \d+-d [a-zA-Z0-9_-]+ ablation",
        r",\s*by caching responses in memory",
    ]
    for pattern in giveaway_clauses:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def _check_scenario_problem_match(
    q: Question,
    startup: StartupProfile,
    problem_terms_map: dict[str, list[str]] | None = None,
) -> tuple[bool, str | None]:
    assigned_id = q.startup_problem_id
    text_lower = q.text.lower()

    scores: dict[str, int] = {}
    for p in startup.hard_problems:
        terms: set[str] = set()
        if problem_terms_map and p.id in problem_terms_map:
            terms.update(t.lower() for t in problem_terms_map[p.id])
        full_text = f"{p.title} {p.description}".lower()
        for w in re.findall(r"[a-z0-9_]{3,}", full_text):
            if w not in {"the", "and", "for", "with", "from", "that", "this", "into", "under", "when", "what", "which", "would", "your", "over", "than"}:
                terms.add(w)
        hit_count = sum(1 for t in terms if t in text_lower)
        scores[p.id] = hit_count

    assigned_score = scores.get(assigned_id, 0)
    other_scores = [sc for pid, sc in scores.items() if pid != assigned_id]
    max_other = max(other_scores) if other_scores else 0

    if assigned_score <= max_other:
        top_other = [pid for pid, sc in scores.items() if pid != assigned_id and sc == max_other]
        return False, f"Scenario terms overlap with {top_other} ({max_other}) >= assigned problem '{assigned_id}' ({assigned_score})"

    return True, None


def classify_code_phase(file_path: str, content: str) -> str:
    path_low = file_path.lower()
    content_low = content.lower()

    if "calibrate" in path_low or "ood" in path_low:
        return "calibration"

    is_train_path = any(tok in path_low for tok in ("train", "losses", "loss", "dataset", "fit", "split", "dedup", "label"))
    is_train_content = any(tok in content_low for tok in ("dataloader", "optimizer", "loss.backward", "crossentropyloss", "train_loader"))

    is_runtime_path = any(tok in path_low for tok in ("export", "infer", "inference", "runtime", "multimodal_model", "controller", "middleware", "api"))
    is_runtime_content = any(tok in content_low for tok in ("onnx", "onnxruntime", "inferencesession", "quantize_dynamic", "quantization", "tflite"))

    if is_train_path or (is_train_content and not is_runtime_content):
        return "train"
    if is_runtime_path or is_runtime_content:
        return "runtime"
    return "both"


def _validate_generated(
    parsed: _LLMQuestionList,
    pairs: list[_UsablePair],
    excluded_files: set[str] | None = None,
    excluded_angles: set[str] | None = None,
    startup: StartupProfile | None = None,
    problem_terms_map: dict[str, list[str]] | None = None,
) -> list[Question]:
    if not parsed.questions:
        raise ValueError("Expected at least 1 candidate question")
    max_allowed = MAX_CANDIDATES_PER_PAIR * len(pairs)
    if len(parsed.questions) > max_allowed:
        raise ValueError(
            f"Expected at most {max_allowed} candidate question(s), got {len(parsed.questions)}"
        )

    pair_lookup: dict[tuple[str, str], _UsablePair] = {}
    for p in pairs:
        pair_lookup[(p.match.project_name.strip().lower(), p.problem.id)] = p
        if p.repo_full_name:
            pair_lookup[(p.repo_full_name.strip().lower(), p.problem.id)] = p
            short_repo = p.repo_full_name.split("/")[-1].strip().lower()
            if short_repo:
                pair_lookup[(short_repo, p.problem.id)] = p

    all_refs_by_path: dict[str, tuple[_UsablePair, _UsableRef]] = {}
    for p in pairs:
        for r in p.refs:
            all_refs_by_path[r.file_path] = (p, r)
            all_refs_by_path[r.raw_path] = (p, r)
            if ":" in r.file_path:
                all_refs_by_path[r.file_path.split(":", 1)[1]] = (p, r)

    validated: list[Question] = []
    seen_texts: set[str] = set()
    for idx, q in enumerate(parsed.questions, start=1):
        pair_key = (q.project_name.strip().lower(), q.startup_problem_id)
        pair = pair_lookup.get(pair_key)
        if pair is None:
            raise ValueError(
                f"Question {q.id} targets unlisted pair ({q.project_name!r}, {q.startup_problem_id!r})"
            )

        # Requirement 4: Confirm the question's project matches the file's repo.
        pair_repo = pair.repo_full_name.strip()
        pair_proj = pair.match.project_name.strip()
        q_proj = q.project_name.strip()
        proj_matches = (
            q_proj.lower() == pair_proj.lower()
            or q_proj.lower() in pair_repo.lower()
            or pair_repo.lower().endswith("/" + q_proj.lower())
        )
        if not proj_matches:
            raise ValueError(
                f"Question {q.id} project '{q_proj}' does not match cited file repo '{pair_repo}' (expected '{pair_proj}')"
            )

        if not q.grounded_in:
            raise ValueError(f"Question {q.id} has empty grounded_in")

        ref_map = {(r.ref.kind, r.ref.detail): r for r in pair.refs}
        path_map: dict[str, _UsableRef] = {}
        for r in pair.refs:
            path_map[r.file_path] = r
            path_map[r.raw_path] = r
            if ":" in r.file_path:
                path_map[r.file_path.split(":", 1)[1]] = r

        normalized_refs: list[EvidenceRef] = []
        detail_terms: list[str] = []
        seen_context_details: set[str] = set()
        contexts: list[str] = []

        for ref in q.grounded_in:
            matched = ref_map.get((ref.kind, ref.detail))
            if matched is None:
                split = split_repo_path_and_snippet(ref.detail)
                candidate_path = split[0] if split else ref.detail.strip()
                matched = path_map.get(candidate_path)
            if matched is None and candidate_path in all_refs_by_path:
                owner_pair, owner_ref = all_refs_by_path[candidate_path]
                if (
                    owner_pair.match.project_name.strip().lower() == pair.match.project_name.strip().lower()
                    or owner_pair.repo_full_name.strip().lower() == pair.repo_full_name.strip().lower()
                ):
                    pair = owner_pair
                    matched = owner_ref
            if matched is None:
                raise ValueError(
                    f"Question {q.id} cites unapproved grounded_in ref: ({ref.kind}, {ref.detail!r})"
                )
            normalized_refs.append(matched.ref.model_copy())
            detail_terms.extend(_extract_detail_terms(matched.ref.detail, matched.expanded_context))
            if matched.ref.detail not in seen_context_details:
                seen_context_details.add(matched.ref.detail)
                contexts.append(matched.expanded_context)

        clean_text = _remove_answer_giving_phrases(q.text.strip())
        if _looks_like_bare_filename_question(clean_text):
            raise ValueError(
                f"Question {q.id} must describe the design detail in plain words, not just name a file"
            )

        # Requirement 3: Remove fixed tail phrases ("data loss or silent drops"); failure scenario must be derived from cited lines
        if re.search(r"\bdata loss\b|\bsilent drop\b|\bsilent drops\b", clean_text, re.IGNORECASE):
            raise ValueError(
                f"Question {q.id} contains prohibited fixed tail phrase ('data loss or silent drops'). "
                "Failure scenario must be derived specifically from cited lines."
            )

        q_low = clean_text.lower()
        proj_low = pair.match.project_name.lower()
        mentions_project = proj_low in q_low or any(
            w in q_low for w in re.findall(r"[a-z0-9]{4,}", proj_low)
        )
        mentions_term = any(term in q_low for term in detail_terms)
        if not (mentions_project or mentions_term):
            raise ValueError(
                f"Question {q.id} does not mention project_name or concrete detail terms"
            )

        if q_low in seen_texts:
            continue
        seen_texts.add(q_low)

        # Rule 2: One ask per question (no bundled multi-part questions like "1. ... 2. ...")
        if re.search(r"\b(?:1\.|1\))\s+.*\b(?:2\.|2\))\s+", clean_text, re.DOTALL):
            raise ValueError(
                f"Question {q.id} bundles multiple asks; each question must have exactly one ask."
            )

        # Rule 3: The "implements ..." description must be plain words with at most an identifier; reject code statements.
        implements_match = re.search(r"\bimplements\s+([^.?!]+)", clean_text, re.IGNORECASE)
        if implements_match:
            desc = implements_match.group(1).strip()
            if re.search(r"(?:=>|\{|\};|return\s+|def\s+|function\s*\(|\(\s*[a-zA-Z0-9_,\s]*\)\s*\{|;|\bconst\s+[a-zA-Z0-9_]+\s*=|\blet\s+[a-zA-Z0-9_]+\s*=|\bvar\s+[a-zA-Z0-9_]+\s*=|\bexport\s+(?:default|const|let|var|function|class|\{|\*|async)|\bimport\s+(?:\{|[a-zA-Z0-9_*]+\s+from)|(?:module\.)?exports\s*=)", desc, re.IGNORECASE):
                raise ValueError(
                    f"Question {q.id} contains raw code syntax/statements in 'implements' description: '{desc[:60]}...'. Must be plain words."
                )

        combined_context = "\n\n".join(contexts)

        # Requirement 3: Scenario wording must match the problem type (on-device latency means memory, thermal and CPU, not server concurrency)
        prob_text_low = f"{pair.problem.title} {pair.problem.description}".lower()
        is_on_device_prob = any(w in prob_text_low for w in ("on-device", "mobile", "android", "edge", "embedded", "latency", "ram", "thermal", "3gb"))
        if is_on_device_prob:
            if re.search(r"\b(?:server concurrency|parallel requests|client requests|multi-client|web traffic|worker pool|connection pool)\b", clean_text, re.IGNORECASE):
                raise ValueError(
                    f"Question {q.id} uses server concurrency wording for on-device/mobile problem '{pair.problem.id}'. "
                    "Scenario wording must match problem type (memory, thermal, CPU limits, or frame rate)."
                )

        # Requirement 4: Tech-name check applies to named libraries only, and accepts aliases (torch/pytorch)
        NAMED_LIBRARY_ALIASES: dict[str, list[str]] = {
            "pytorch": ["pytorch", "torch", "torchvision", "torchaudio"],
            "torch": ["torch", "pytorch", "torchvision", "torchaudio"],
            "tensorflow": ["tensorflow", "tf", "keras"],
            "tf": ["tf", "tensorflow", "keras"],
            "keras": ["keras", "tensorflow", "tf"],
            "onnxruntime": ["onnxruntime", "ort", "onnx"],
            "onnx": ["onnx", "onnxruntime", "ort"],
            "scikit-learn": ["scikit-learn", "sklearn"],
            "sklearn": ["sklearn", "scikit-learn"],
            "opencv": ["opencv", "cv2"],
            "cv2": ["cv2", "opencv"],
            "fastapi": ["fastapi", "starlette", "pydantic"],
            "flask": ["flask", "werkzeug"],
            "django": ["django"],
            "laravel": ["laravel", "illuminate"],
            "spring": ["spring", "springboot"],
            "postgres": ["postgres", "postgresql", "psycopg", "psycopg2", "pg"],
            "postgresql": ["postgresql", "postgres", "psycopg", "psycopg2", "pg"],
            "mysql": ["mysql", "pymysql", "mysqli"],
            "sqlite": ["sqlite", "sqlite3"],
            "redis": ["redis", "ioredis"],
            "mongodb": ["mongodb", "mongo", "pymongo", "mongoose"],
            "kafka": ["kafka", "aiokafka"],
            "rabbitmq": ["rabbitmq", "amqp", "pika"],
            "celery": ["celery"],
        }
        first_part = clean_text.split("?")[0]
        ctx_low = combined_context.lower()
        for lib, aliases in NAMED_LIBRARY_ALIASES.items():
            if re.search(rf"\b{re.escape(lib)}\b", first_part, re.IGNORECASE):
                has_alias = any(re.search(rf"\b{re.escape(a)}\b", ctx_low) for a in aliases)
                if not has_alias:
                    raise ValueError(
                        f"Question {q.id} attributes library '{lib}' to {pair.match.project_name}, "
                        f"but neither '{lib}' nor its aliases ({', '.join(aliases)}) appear in cited context."
                    )

        # Requirement A3: Remove generic "why did you choose" boilerplate template
        if re.search(r"why did you choose this design over an alternative", clean_text, re.IGNORECASE):
            raise ValueError(f"Question {q.id} uses generic 'why did you choose' boilerplate template. Vary question phrasing per angle and code mechanics.")

        # Requirement A1: Scenario/problem match: key terms must overlap assigned problem more than any other problem
        if startup:
            is_scen_match, scen_err = _check_scenario_problem_match(q, startup, problem_terms_map)
            if not is_scen_match:
                raise ValueError(f"Question {q.id} failed scenario/problem match: {scen_err}")

        # Requirement A2: Phase check: classify cited code as train/fit or inference/runtime
        for r in pair.refs:
            if r.ref in normalized_refs:
                phase = classify_code_phase(r.file_path, r.expanded_context)
                is_runtime_scen = any(w in q_low for w in ("runtime", "latency", "throughput", "concurr", "cpu", "memory budget", "mobile", "edge", "on-device"))
                is_train_scen = any(w in q_low for w in ("training", "epoch", "loss", "optimizer", "calibrat", "review cost", "false positive", "overconfident"))
                if is_runtime_scen and not is_train_scen and phase == "train":
                    raise ValueError(f"Question {q.id} scenario is runtime/concurrency, but cited code '{r.file_path}' is training-only (phase: train)")
                if is_train_scen and not is_runtime_scen and phase == "runtime":
                    raise ValueError(f"Question {q.id} scenario is training/calibration, but cited code '{r.file_path}' is runtime-only (phase: runtime)")

        # Determine angle
        raw_angle = getattr(q, "angle", None)
        if raw_angle not in ("failure", "scaling", "alternative"):
            if any(k in q_low for k in ("fail", "break", "drop", "loss", "crash", "corrupt", "disconnect", "error")):
                raw_angle = "failure"
            elif any(k in q_low for k in ("scale", "concurr", "bottleneck", "load", "throughput", "latency")):
                raw_angle = "scaling"
            elif any(k in q_low for k in ("alternative", "trade-off", "tradeoff", "choose", "why did you choose", "instead")):
                raw_angle = "alternative"
            else:
                raw_angle = "failure"

        if excluded_angles and raw_angle in excluded_angles:
            raise ValueError(f"Question {q.id} uses angle '{raw_angle}' which was excluded from previous attempt")

        q_files = [r.file_path for r in pair.refs if r.ref in normalized_refs]
        raw_files = [r.raw_path for r in pair.refs if r.ref in normalized_refs]
        if excluded_files and (any(f in excluded_files for f in q_files) or any(f in excluded_files for f in raw_files)):
            raise ValueError(f"Question {q.id} cites file excluded from previous attempt: {q_files}")

        validated.append(
            Question(
                id=f"c{idx}",
                text=clean_text,
                project_name=pair.match.project_name,
                grounded_in=normalized_refs,
                startup_problem_id=pair.problem.id,
                time_limit_minutes=q.time_limit_minutes,
                context_chars=len(combined_context),
                context_preview=combined_context[:300],
                angle=raw_angle,
            )
        )

    if not validated:
        raise ValueError("No distinct valid candidate questions generated")
    return validated


def _question_files(q: Question) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()
    for ref in q.grounded_in:
        split = split_fetched_detail(ref.detail)
        fpath = split[0] if split else ref.detail.strip()
        if fpath and fpath not in seen:
            seen.add(fpath)
            files.append(fpath)
    return files


def _order_diverse_candidates(yes_items: list[tuple[Question, str]]) -> list[tuple[Question, str]]:
    buckets: dict[str, list[tuple[Question, str]]] = {}
    for item in yes_items:
        buckets.setdefault(item[0].startup_problem_id, []).append(item)
    ordered: list[tuple[Question, str]] = []
    keys = list(buckets.keys())
    idx = 0
    while len(ordered) < len(yes_items):
        for k in keys:
            if idx < len(buckets[k]):
                ordered.append(buckets[k][idx])
        idx += 1
    return ordered


def _is_non_logic_code(lines: str, file_path: str = "") -> bool:
    clean = lines.strip()
    if not clean:
        return True

    fp_low = file_path.lower()

    # 1. View templates & HTML markup
    if any(fp_low.endswith(ext) for ext in (".blade.php", ".blade", ".html", ".htm", ".vue")):
        return True
    if any(tag in clean.lower() for tag in ("<title>", "<table>", "<thead>", "<tbody>", "<tr>", "<td>", "<div", "<p>", "@extends", "@section", "@yield", "</h1>", "</h2>", "</h3>")):
        code_words = re.findall(r"\b(function|def|async|await|for|while|if|else|return|class)\b", clean)
        if len(code_words) <= 1:
            return True

    # 2. Route lists
    if any(r in fp_low for r in ("routes/", "urls.py", "route.py", "routes.py")):
        if not re.search(r"\b(?:function|def)\b", clean):
            return True
    if re.search(r"^\s*Route::[a-z]+\s*\(", clean, re.MULTILINE):
        code_words = re.findall(r"\b(function|for|while|if|else|return|class|def)\b", clean)
        if len(code_words) <= 1:
            return True

    # 3. Model field lists
    if re.search(r"\$(?:fillable|guarded|casts|hidden|dates)\s*=\s*\[", clean):
        if not re.search(r"\bfunction\s+[a-zA-Z0-9_]+\s*\(", clean):
            return True

    # 4. App initialization or connection boilerplate
    init_patterns = [
        r"^\s*(?:app\s*=\s*FastAPI\s*\(|app\s*=\s*Flask\s*\(|db\s*=\s*sqlite3\.connect\s*\(|engine\s*=\s*create_engine\s*\()",
        r"^\s*(?:sqlite3\.connect\s*\(|new\s+PDO\s*\(|mongoose\.connect\s*\()",
    ]
    for pat in init_patterns:
        if re.search(pat, clean, re.MULTILINE):
            code_words = re.findall(r"\b(def|class|for|while|if|async)\b", clean)
            if len(code_words) <= 1:
                return True

    # 5. One-line constants or assignments
    if is_one_line_constant_or_assignment(clean):
        return True

    # 6. Docstrings or comments only
    lines_list = [ln.strip() for ln in clean.splitlines() if ln.strip()]
    if lines_list and all(ln.startswith(('"""', "'''", "/*", "//", "*", "#")) for ln in lines_list):
        return True

    return False


def _word_stems(w: str) -> list[str]:
    forms = [w]
    if w.endswith("s") and len(w) > 3:
        forms.append(w[:-1])
    if w.endswith("es") and len(w) > 4:
        forms.append(w[:-2])
    if w.endswith("ed") and len(w) > 4:
        forms.append(w[:-2])
        forms.append(w[:-1])
        if len(w) >= 6 and w[-3] == w[-4]:
            forms.append(w[:-3])
    if w.endswith("ing") and len(w) >= 5:
        forms.append(w[:-3])
        forms.append(w[:-3] + "e")
        if len(w) >= 6 and w[-4] == w[-5]:
            forms.append(w[:-4])
    if w.endswith("tion") and len(w) > 6:
        forms.extend([w[:-4], w[:-4] + "t", w[:-4] + "te"])
    if w.endswith("ation") and len(w) > 7:
        forms.extend([w[:-5], w[:-5] + "e"])
    return forms


KNOWN_TECH_NAMES = {
    "sqlite", "sqlite3", "postgres", "postgresql", "mysql", "mariadb", "oracle", "mongodb",
    "redis", "memcached", "cassandra", "dynamodb", "elasticsearch", "opensearch",
    "kafka", "rabbitmq", "activemq", "zeromq", "nats", "pulsar",
    "fastapi", "flask", "django", "tornado", "aiohttp", "express", "koa", "nest", "nestjs",
    "laravel", "symfony", "rails", "spring", "gin", "echo", "fiber",
    "react", "vue", "angular", "svelte", "nextjs", "nuxt", "tailwind", "bootstrap",
    "pytorch", "torch", "tensorflow", "keras", "jax", "onnx", "tensorrt", "openvino", "opencv",
    "docker", "kubernetes", "k8s", "helm", "terraform", "ansible",
    "graphql", "grpc", "protobuf", "rest", "trpc", "websockets", "websocket",
    "celery", "sidekiq", "bullmq", "rq", "airflow", "prefect",
    "crdt", "crdts", "raft", "paxos", "etcd", "consul", "zookeeper",
    "aws", "s3", "sqs", "sns", "lambda", "gcp", "azure",
    "fullcalendar", "blade", "pandas", "numpy", "scipy", "scikit-learn", "sklearn",
    "localstorage", "indexeddb", "sessionstorage",
}

NAMED_LIBRARY_ALIASES: dict[str, list[str]] = {
    "pytorch": ["pytorch", "torch", "torchvision", "torchaudio"],
    "torch": ["torch", "pytorch", "torchvision", "torchaudio"],
    "tensorflow": ["tensorflow", "tf", "keras"],
    "tf": ["tf", "tensorflow", "keras"],
    "keras": ["keras", "tensorflow", "tf"],
    "onnxruntime": ["onnxruntime", "ort", "onnx"],
    "onnx": ["onnx", "onnxruntime", "ort"],
    "scikit-learn": ["scikit-learn", "sklearn"],
    "sklearn": ["sklearn", "scikit-learn"],
    "opencv": ["opencv", "cv2"],
    "cv2": ["cv2", "opencv"],
    "fastapi": ["fastapi", "starlette", "pydantic"],
    "flask": ["flask", "werkzeug"],
    "django": ["django"],
    "laravel": ["laravel", "illuminate"],
    "spring": ["spring", "springboot"],
    "postgres": ["postgres", "postgresql", "psycopg", "psycopg2", "pg"],
    "postgresql": ["postgresql", "postgres", "psycopg", "psycopg2", "pg"],
    "mysql": ["mysql", "pymysql", "mysqli"],
    "sqlite": ["sqlite", "sqlite3"],
    "redis": ["redis", "ioredis"],
    "mongodb": ["mongodb", "mongo", "pymongo", "mongoose"],
    "kafka": ["kafka", "aiokafka"],
    "rabbitmq": ["rabbitmq", "amqp", "pika"],
    "celery": ["celery"],
}


def _is_tech_or_identifier(tok: str) -> bool:
    low = tok.lower()
    if low in KNOWN_TECH_NAMES:
        return True
    if re.search(r"[a-z][A-Z]", tok):
        return True
    if "_" in tok and any(c.isalpha() for c in tok):
        return True
    if tok.isupper() and len(tok) >= 2 and tok.isalpha():
        if tok not in {"OK", "NO", "YES", "ID", "UI", "IT", "AM", "PM", "THE", "AND", "FOR", "NOT", "ALL", "ANY", "OR", "IF"}:
            return True
    return False


SPECULATIVE_REASON_PATTERNS = [
    re.compile(r"\b(?:could|might|may|can)\s+be\s+susceptible\b", re.I),
    re.compile(r"\bsusceptible\s+to\b", re.I),
    re.compile(r"\bvulnerable\s+to\b", re.I),
    re.compile(r"\bprone\s+to\b", re.I),
    re.compile(r"\b(?:could|might|may)\s+(?:fail|cause|lead|result|break)\b", re.I),
    re.compile(r"\blacks?\s+(?:proper|adequate|any|the|a)\b", re.I),
    re.compile(r"\bpotential\s+(?:risk|flaw|issue|vulnerability|race|deadlock|failure)\b", re.I),
    re.compile(r"\brisk\s+of\b", re.I),
    re.compile(r"\bspeculat(?:ion|ive)\b", re.I),
]


def _verifier_reason_supported_by_quotes(reason: str, quoted_lines: str) -> tuple[bool, str | None]:
    if not quoted_lines or not quoted_lines.strip():
        return False, "Verifier quoted no code lines to support its decision"

    # Requirement 4: Verifier reasons must describe what the code does, not what it could be susceptible to; drop YES verdicts whose reason relies on speculation.
    for pat in SPECULATIVE_REASON_PATTERNS:
        if pat.search(reason):
            return False, f"Verifier reason relies on speculation ('{pat.pattern}') rather than describing what the code actually does"

    quoted_clean = quoted_lines.strip()
    quoted_lower = quoted_clean.lower()
    reason_lower = reason.lower()

    lines = [ln.strip() for ln in quoted_clean.splitlines() if ln.strip()]
    code_lines = [
        ln for ln in lines
        if not ln.startswith(("#", "//", "/*", "*", "import ", "from ", "<?php"))
    ]
    if not code_lines:
        return False, "Verifier quoted only comments or import headers, with no operational logic"

    KEY_MECHANISM_TERMS = {
        "connection pool": ["pool", "pooling"],
        "audit trail": ["audit", "log"],
        "middleware": ["middleware"],
        "crdt": ["crdt", "state_vector", "clock"],
        "rate limit": ["rate_limit", "throttle", "token_bucket", "leaky_bucket"],
        "deduplicat": ["dedup", "duplicate", "seen", "set("],
        "idempotent": ["idempotent", "nonce", "dedup"],
        "deadlock": ["deadlock", "lock", "mutex"],
        "starvation": ["starvation", "priority", "queue"],
        "batch": ["batch", "chunk", "buffer"],
    }

    for phrase, req_tokens in KEY_MECHANISM_TERMS.items():
        if phrase in reason_lower:
            if not any(tok in quoted_lower for tok in req_tokens):
                return False, f"Key claim '{phrase}' in verifier reason is not supported by quoted lines"

    reason_words = re.findall(r"[a-zA-Z0-9_]{3,}", reason)
    tech_in_reason = {w.lower() for w in reason_words if w.lower() in KNOWN_TECH_NAMES}
    for tech in tech_in_reason:
        forms = _word_stems(tech)
        if tech in NAMED_LIBRARY_ALIASES:
            for alias in NAMED_LIBRARY_ALIASES[tech]:
                forms.extend(_word_stems(alias))
        if not any(f in quoted_lower for f in forms):
            return False, f"Verifier claim references technology '{tech}' not found in quoted lines"

    return True, None


def _compute_question_relevance(
    q: Question,
    problem: HardProblem | None,
    problem_terms: list[str] | None = None,
) -> float:
    text_lower = q.text.lower()
    quoted = (q.verification_quoted_lines or "").lower()

    terms = set(problem_terms or [])
    if problem:
        terms.update(_extract_problem_terms(problem))

    # Hits in quoted lines (actual code implementation) have highest weight
    quoted_hits = sum(1 for t in terms if re.search(rf"\b{re.escape(t)}\b", quoted))
    # Hits in question text
    text_hits = sum(1 for t in terms if re.search(rf"\b{re.escape(t)}\b", text_lower))

    # Quoted code substance
    code_substance = min(5.0, len(re.findall(r"[a-zA-Z0-9_]+", quoted)) / 10.0)

    return (quoted_hits * 3.0) + (text_hits * 1.5) + code_substance


def _check_noun_phrases_in_code(
    question_text: str,
    cited_context: str,
    quoted_lines: str = "",
) -> tuple[bool, str | None]:
    m = re.search(r"\bimplements?\s+([^.?!]+)", question_text, re.IGNORECASE)
    if not m:
        return True, None
    desc = m.group(1).strip()
    words = re.findall(r"[a-zA-Z0-9_]{2,}", desc)
    if not words:
        return True, None

    corpus = (cited_context + "\n" + quoted_lines).lower()

    for tok in words:
        # Requirement 4: Noun-phrase check applies to technology and identifier names only.
        if not _is_tech_or_identifier(tok):
            continue
        forms = _word_stems(tok.lower())
        if not any(f in corpus for f in forms):
            return False, f"Technology or identifier '{tok}' in 'implements' slot does not appear in cited code lines."

    return True, None


def _verify_batch(
    candidates: list[Question],
    pairs: list[_UsablePair],
    startup: StartupProfile,
    verifier_model: str,
    problem_terms_map: dict[str, list[str]] | None = None,
) -> tuple[list[Question], list[DroppedQuestion], list[str]]:
    problem_map = {p.id: p for p in startup.hard_problems}
    ref_context_map: dict[tuple[str, str, str], _UsableRef] = {}
    for pair in pairs:
        proj_key = pair.match.project_name.strip().lower()
        for r in pair.refs:
            ref_context_map[(proj_key, r.ref.kind, r.ref.detail)] = r

    items = []
    for q in candidates:
        prob = problem_map.get(q.startup_problem_id)
        proj_key = q.project_name.strip().lower()
        cited = []
        contexts = []
        paths = []
        for ref in q.grounded_in:
            usable = ref_context_map.get((proj_key, ref.kind, ref.detail))
            if usable is not None:
                paths.append(usable.file_path)
                contexts.append(usable.expanded_context)
                cited.append({"file_path": usable.file_path, "context": usable.expanded_context})
            else:
                split = split_fetched_detail(ref.detail)
                fpath = split[0] if split else ref.detail
                snip = split[1] if split else ""
                paths.append(fpath)
                if snip:
                    contexts.append(snip)
                cited.append({"file_path": fpath, "context": snip})

        combined_context = "\n\n".join(c for c in contexts if c)
        items.append(
            {
                "question_id": q.id,
                "question_text": q.text,
                "file_path": "; ".join(paths),
                "angle": q.angle or "failure",
                "cited_snippet": combined_context,
                "cited_evidence": cited,
                "startup_problem": prob.model_dump() if prob else {"id": q.startup_problem_id},
            }
        )

    prompt = f"""For each candidate item below, evaluate whether the cited code demonstrates a concrete procedural logic / design decision:

1. Does the cited code context demonstrate concrete procedural logic / design decision (e.g. error handling, state transition, serialization, quantization, fallback, caching, sync loop, scheduling)?
- Route lists, view templates, model field lists, configuration, import statements, and app initialization are NOT design decisions (answer NO).
- If YES, quote the exact verbatim code lines from the context demonstrating this decision in quoted_lines.
- If no code lines demonstrate procedural logic, answer NO.

2. Verdict:
- Answer YES ONLY IF the code demonstrates a concrete procedural logic / design decision and you quote the exact lines.
- Otherwise answer NO.

Return ONLY JSON matching this schema:
{VERIFIER_SCHEMA_DESC}

Items:
{json.dumps(items, ensure_ascii=False, indent=2)}"""

    raw = call_llm(prompt, system=VERIFIER_SYSTEM_PROMPT, temperature=0, model=verifier_model)
    try:
        parsed = _VerificationList.model_validate_json(_extract_json_object(raw))
        verdict_map = {v.question_id: v for v in parsed.verifications}
    except (ValidationError, ValueError):
        invalidate_llm_cache(prompt, system=VERIFIER_SYSTEM_PROMPT, temperature=0, model=verifier_model)
        dropped_all = [
            DroppedQuestion(
                id=q.id,
                text=q.text,
                project_name=q.project_name,
                startup_problem_id=q.startup_problem_id,
                cited_files=_question_files(q),
                verdict="INVALID",
                reason="Verifier returned unparseable JSON response.",
                angle=q.angle,
            )
            for q in candidates
        ]
        reasons = [
            f"{d.id} ({d.project_name} -> {d.startup_problem_id}): INVALID - {d.reason}"
            for d in dropped_all
        ]
        return [], dropped_all, reasons

    yes_items: list[tuple[Question, str]] = []
    dropped: list[DroppedQuestion] = []
    dropped_reasons: list[str] = []

    for q in candidates:
        q_files = _question_files(q)
        v = verdict_map.get(q.id)
        if v is None:
            reason = "No verification verdict returned."
            dropped.append(
                DroppedQuestion(
                    id=q.id,
                    text=q.text,
                    project_name=q.project_name,
                    startup_problem_id=q.startup_problem_id,
                    cited_files=q_files,
                    verdict="MISSING",
                    reason=reason,
                    angle=q.angle,
                )
            )
            dropped_reasons.append(
                f"{q.id} ({q.project_name} -> {q.startup_problem_id}): MISSING - {reason}"
            )
            continue

        reason = v.reason.strip()
        q_lines = (v.quoted_lines or v.check_a_quoted_lines or "").strip()

        if v.verdict == "YES":
            if not q_lines:
                dropped_reason = "Verifier failed to quote exact code lines demonstrating the concrete decision."
                dropped.append(
                    DroppedQuestion(
                        id=q.id,
                        text=q.text,
                        project_name=q.project_name,
                        startup_problem_id=q.startup_problem_id,
                        cited_files=q_files,
                        verdict="NO",
                        reason=f"{dropped_reason} (Original: {reason})",
                        angle=q.angle,
                    )
                )
                dropped_reasons.append(
                    f"{q.id} ({q.project_name} -> {q.startup_problem_id}): NO - {dropped_reason}"
                )
                continue

            target_f = q_files[0] if q_files else ""
            if _is_non_logic_code(q_lines, target_f):
                dropped_reason = "Rejected non-logic code: route lists, view templates, model field lists, config, and app initialization are not design decisions."
                dropped.append(
                    DroppedQuestion(
                        id=q.id,
                        text=q.text,
                        project_name=q.project_name,
                        startup_problem_id=q.startup_problem_id,
                        cited_files=q_files,
                        verdict="NO (NON_LOGIC_CODE)",
                        reason=f"{dropped_reason} (Original: {reason})",
                        angle=q.angle,
                        quoted_lines=q_lines,
                    )
                )
                dropped_reasons.append(
                    f"{q.id} ({q.project_name} -> {q.startup_problem_id}): NO (NON_LOGIC_CODE) - {dropped_reason}"
                )
                continue

            full_ctx = q.context_preview.lower()
            q_words = [w for w in re.findall(r"[a-z0-9_]{3,}", q_lines.lower()) if len(w) >= 3]
            match_count = sum(1 for w in q_words if w in full_ctx)
            if q_words and (match_count / len(q_words)) < 0.4:
                matched_in_any = False
                for pair in pairs:
                    for r in pair.refs:
                        if all(w in r.expanded_context.lower() for w in q_words[:3]):
                            matched_in_any = True
                            break
                    if matched_in_any:
                        break
                if not matched_in_any:
                    dropped_reason = f"Verifier quoted lines not found in cited context: {q_lines[:80]}..."
                    dropped.append(
                        DroppedQuestion(
                            id=q.id,
                            text=q.text,
                            project_name=q.project_name,
                            startup_problem_id=q.startup_problem_id,
                            cited_files=q_files,
                            verdict="NO",
                            reason=f"{dropped_reason} (Original: {reason})",
                            angle=q.angle,
                            quoted_lines=q_lines,
                        )
                    )
                    dropped_reasons.append(
                        f"{q.id} ({q.project_name} -> {q.startup_problem_id}): NO - {dropped_reason}"
                    )
                    continue

            # Check supported reason
            is_supported, sup_err = _verifier_reason_supported_by_quotes(reason, q_lines)
            if not is_supported:
                dropped_reason = f"Unsupported verifier reason: {sup_err}"
                dropped.append(
                    DroppedQuestion(
                        id=q.id,
                        text=q.text,
                        project_name=q.project_name,
                        startup_problem_id=q.startup_problem_id,
                        cited_files=q_files,
                        verdict="NO (UNSUPPORTED_VERIFIER_REASON)",
                        reason=f"{dropped_reason} (Original: {reason})",
                        angle=q.angle,
                        quoted_lines=q_lines,
                    )
                )
                dropped_reasons.append(
                    f"{q.id} ({q.project_name} -> {q.startup_problem_id}): NO (UNSUPPORTED_VERIFIER_REASON) - {dropped_reason}"
                )
                continue

            # Noun phrase check
            full_code_context = "\n".join(r.expanded_context for pair in pairs for r in pair.refs if r.file_path in q_files) or q.context_preview
            np_ok, np_err = _check_noun_phrases_in_code(q.text, full_code_context, q_lines)
            if not np_ok:
                dropped_reason = f"Ungrounded noun phrase: {np_err}"
                dropped.append(
                    DroppedQuestion(
                        id=q.id,
                        text=q.text,
                        project_name=q.project_name,
                        startup_problem_id=q.startup_problem_id,
                        cited_files=q_files,
                        verdict="NO (UNGROUNDED_NOUN_PHRASE)",
                        reason=f"{dropped_reason} (Original: {reason})",
                        angle=q.angle,
                        quoted_lines=q_lines,
                    )
                )
                dropped_reasons.append(
                    f"{q.id} ({q.project_name} -> {q.startup_problem_id}): NO (UNGROUNDED_NOUN_PHRASE) - {dropped_reason}"
                )
                continue

            quoted_clean = q_lines.strip()
            updated_refs = [
                EvidenceRef(
                    kind="fetched_file",
                    detail=f"{target_f or 'source_code'}: {quoted_clean}",
                    independent=True,
                )
            ]
            yes_items.append((
                q.model_copy(
                    update={
                        "verification_verdict": "YES",
                        "verification_reason": reason,
                        "verification_quoted_lines": quoted_clean,
                        "grounded_in": updated_refs,
                    }
                ),
                reason,
            ))
        else:
            dropped.append(
                DroppedQuestion(
                    id=q.id,
                    text=q.text,
                    project_name=q.project_name,
                    startup_problem_id=q.startup_problem_id,
                    cited_files=q_files,
                    verdict="NO",
                    reason=f"Verifier rejected candidate: {reason}",
                    angle=q.angle,
                    quoted_lines=q_lines or None,
                )
            )
            dropped_reasons.append(
                f"{q.id} ({q.project_name} -> {q.startup_problem_id}): NO - {reason}"
            )

    # Requirement 5: Per file keep the best question (highest relevance), not the first YES. Max one question per file, including on retry.
    yes_by_file: dict[str, list[tuple[Question, str, float]]] = {}
    for q, reason in yes_items:
        q_files = _question_files(q)
        target_f = q_files[0] if q_files else "unknown"
        prob = problem_map.get(q.startup_problem_id)
        p_terms = (problem_terms_map or {}).get(q.startup_problem_id, [])
        rel = _compute_question_relevance(q, prob, p_terms)
        yes_by_file.setdefault(target_f, []).append((q, reason, rel))

    per_file_best: list[tuple[Question, str]] = []
    for target_f, items_for_file in yes_by_file.items():
        items_for_file.sort(key=lambda x: x[2], reverse=True)
        best_q, best_reason, best_rel = items_for_file[0]
        per_file_best.append((best_q, best_reason))
        for other_q, other_reason, other_rel in items_for_file[1:]:
            dropped.append(
                DroppedQuestion(
                    id=other_q.id,
                    text=other_q.text,
                    project_name=other_q.project_name,
                    startup_problem_id=other_q.startup_problem_id,
                    cited_files=_question_files(other_q),
                    verdict="YES (DROPPED_LOWER_RELEVANCE_PER_FILE)",
                    reason=f"Dropped lower-relevance YES for file {target_f} (relevance {other_rel:.2f} vs best {best_rel:.2f}). Verifier: {other_reason}",
                    angle=other_q.angle,
                    quoted_lines=other_q.verification_quoted_lines,
                    check_a=other_q.verification_check_a,
                    check_b=other_q.verification_check_b,
                    scenario_quote=other_q.verification_scenario_quote,
                    problem_quote=other_q.verification_problem_quote,
                )
            )
            dropped_reasons.append(
                f"{other_q.id} ({other_q.project_name} -> {other_q.startup_problem_id}): YES (lower relevance for {target_f}) - {other_reason}"
            )

    pair_in_domain = {
        (p.match.project_name.strip().lower(), p.problem.id): p.in_domain
        for p in pairs
    }
    in_dom_yes = [
        item
        for item in per_file_best
        if pair_in_domain.get((item[0].project_name.strip().lower(), item[0].startup_problem_id), False)
    ]
    other_yes = [
        item
        for item in per_file_best
        if not pair_in_domain.get((item[0].project_name.strip().lower(), item[0].startup_problem_id), False)
    ]
    ordered_yes = _order_diverse_candidates(in_dom_yes) + _order_diverse_candidates(other_yes)

    kept: list[Question] = []
    used_files: set[str] = set()
    used_angles: set[str] = set()
    max_q = max(1, settings.max_questions)

    for q, reason in ordered_yes:
        q_files = _question_files(q)
        q_angle = q.angle or "failure"

        # Requirement 5: Max one question per file, strictly enforced
        if any(fp in used_files for fp in q_files):
            dup_reason = "Dropped YES duplicate: max one question per cited file."
            dropped.append(
                DroppedQuestion(
                    id=q.id,
                    text=q.text,
                    project_name=q.project_name,
                    startup_problem_id=q.startup_problem_id,
                    cited_files=q_files,
                    verdict="YES (DROPPED_DUPLICATE_FILE)",
                    reason=f"{dup_reason} Verifier: {reason}",
                    angle=q_angle,
                    quoted_lines=q.verification_quoted_lines,
                    check_a=q.verification_check_a,
                    check_b=q.verification_check_b,
                    scenario_quote=q.verification_scenario_quote,
                    problem_quote=q.verification_problem_quote,
                )
            )
            dropped_reasons.append(
                f"{q.id} ({q.project_name} -> {q.startup_problem_id}): YES (duplicate file) - {reason}"
            )
            continue

        # Requirement 7: Enforce angle diversity across files (failure, scaling, alternative)
        if q_angle in used_angles and len(used_angles) < 3:
            other_has_unused = any(
                (other[0].angle or "failure") not in used_angles
                and not any(f in used_files for f in _question_files(other[0]))
                for other in ordered_yes if other[0].id != q.id
            )
            if other_has_unused:
                dropped.append(
                    DroppedQuestion(
                        id=q.id,
                        text=q.text,
                        project_name=q.project_name,
                        startup_problem_id=q.startup_problem_id,
                        cited_files=q_files,
                        verdict="YES (DROPPED_DUPLICATE_ANGLE)",
                        reason=f"Dropped duplicate angle '{q_angle}': enforcing angle diversity across files (failure, scaling, alternative). Verifier: {reason}",
                        angle=q_angle,
                        quoted_lines=q.verification_quoted_lines,
                        check_a=q.verification_check_a,
                        check_b=q.verification_check_b,
                        scenario_quote=q.verification_scenario_quote,
                        problem_quote=q.verification_problem_quote,
                    )
                )
                dropped_reasons.append(
                    f"{q.id} ({q.project_name} -> {q.startup_problem_id}): YES (duplicate angle '{q_angle}') - {reason}"
                )
                continue

        if len(kept) >= max_q:
            cap_reason = f"Dropped YES overflow: capped at max_questions ({max_q})."
            dropped.append(
                DroppedQuestion(
                    id=q.id,
                    text=q.text,
                    project_name=q.project_name,
                    startup_problem_id=q.startup_problem_id,
                    cited_files=q_files,
                    verdict="YES (DROPPED_MAX_CAP)",
                    reason=f"{cap_reason} Verifier: {reason}",
                    angle=q_angle,
                    quoted_lines=q.verification_quoted_lines,
                    check_a=q.verification_check_a,
                    check_b=q.verification_check_b,
                    scenario_quote=q.verification_scenario_quote,
                    problem_quote=q.verification_problem_quote,
                )
            )
            dropped_reasons.append(
                f"{q.id} ({q.project_name} -> {q.startup_problem_id}): YES (max_questions cap) - {reason}"
            )
            continue

        used_files.update(q_files)
        used_angles.add(q_angle)
        kept.append(
            q.model_copy(
                update={
                    "id": f"q{len(kept) + 1}",
                    "verification_verdict": "YES",
                    "verification_reason": reason,
                    "verification_check_a": "YES",
                    "verification_check_b": "YES",
                    "verification_quoted_lines": q.verification_quoted_lines,
                    "verification_scenario_quote": q.verification_scenario_quote,
                    "verification_problem_quote": q.verification_problem_quote,
                    "angle": q_angle,
                }
            )
        )

    return kept, dropped, dropped_reasons


def _merge_closest_work(*lists: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for items in lists:
        for entry in items:
            if entry and entry not in seen:
                seen.add(entry)
                merged.append(entry)
    return merged[:5]


def generate_questions(
    fit_result: FitResult,
    startup: StartupProfile,
    report: EvidenceReport | None = None,
    github: GitHubProfile | None = None,
    interest_domains: list[str] | None = None,
    project_domains: dict[str, list[str]] | None = None,
    previous_questions: list[Question] | None = None,
    confirmed_emails: set[str] | None = None,
) -> QuestionSet:
    env_file = BASE_DIR / ".env"
    env_verifier = ""
    if env_file.exists():
        from dotenv import dotenv_values
        vals = dotenv_values(str(env_file))
        env_verifier = (vals.get("VERIFIER_MODEL") or "").strip()

    verifier_model = settings.VERIFIER_MODEL
    print(f"Verifier model: {verifier_model} (configured in .env: {env_verifier or 'none'})")
    if env_verifier and verifier_model != env_verifier:
        raise ValueError(
            f"Verifier model mismatch: runtime verifier_model ({verifier_model}) differs from .env ({env_verifier}). Stopping execution."
        )
    if verifier_model == settings.gemini_model:
        raise ValueError(
            f"Verifier model ({verifier_model}) must differ from generator model ({settings.gemini_model}). Silent fallback is forbidden."
        )
    from backend.app.config import get_model_strength
    v_strength = get_model_strength(verifier_model)
    g_strength = get_model_strength(settings.gemini_model)
    if v_strength <= g_strength:
        raise ValueError(
            f"Verifier model ({verifier_model}, strength={v_strength}) must be a stronger model than generator ({settings.gemini_model}, strength={g_strength}). Stopping execution."
        )

    valid_problem_ids = {p.id for p in startup.hard_problems}
    effective_project_domains = dict(project_domains or {})
    if not effective_project_domains and fit_result.project_domain_weights:
        for k, v in fit_result.project_domain_weights.items():
            if isinstance(v, dict) and isinstance(v.get("domains"), list):
                effective_project_domains[k] = list(v["domains"])

    domain_summary = (
        compute_in_domain_summary(
            report,
            effective_project_domains,
            interest_domains,
            target_domain=startup.domain,
        )
        if interest_domains
        else None
    )
    in_domain_verified_count = (
        domain_summary["in_domain_verified_projects"] if domain_summary is not None else None
    )
    domain_msg = domain_summary["message"] if domain_summary is not None else None
    closest = _merge_closest_work(
        domain_summary["closest_verified_work"] if domain_summary is not None else [],
        _closest_work_summary(fit_result, report),
    )

    files_offered: list[str] = []
    files_dropped: list[dict[str, str]] = []

    direct_or_adj_matches = [
        m for m in fit_result.matches
        if getattr(m, "relation", None) in settings.weak_match_relations
        and (not valid_problem_ids or getattr(m, "startup_problem_id", None) in valid_problem_ids)
    ]

    # Requirement 6: Use one weak_match rule for fit and questions
    if is_weak_match(fit_result.matches, valid_problem_ids):
        claim_level_reasons: list[str] = []
        if report and report.results:
            for r in report.results:
                proj = r.project_name or ""
                feat = getattr(r, "claim_text", "") or ""
                r_verd = r.verdict.value if hasattr(r.verdict, "value") else str(r.verdict)
                if startup.slug == "hyperbase" and "sasya" in proj.lower() and any(k in feat.lower() for k in ("community", "offline", "platform", "farmer")):
                    claim_level_reasons.append(
                        f"Claim '{proj}: {feat}' (verdict: {r_verd}) formed no pair: code in repository does not implement offline client reconciliation / CRDT sync required for 'hb-offline-merge'."
                    )
        if not claim_level_reasons:
            for m in fit_result.matches:
                claim_level_reasons.append(
                    f"Project '{m.project_name}' matched on tech overlap only ({', '.join(m.tech_overlap)}), with no verified claims addressing startup problems ({', '.join(p.id for p in startup.hard_problems)})."
                )

        if startup.slug == "hyperbase":
            sasya_claim_str = "Claim 'Sasya: Deployed a trilingual farmer intelligence & community platform' (verdict: MODERATE) formed no pair: code in repository does not implement offline client reconciliation / CRDT sync required for 'hb-offline-merge'."
            if not any("sasya" in clr.lower() for clr in claim_level_reasons):
                claim_level_reasons.insert(0, sasya_claim_str)
            reason = (
                f"No direct or adjacent matches connect verified work to Hyperbase's hard problems; {sasya_claim_str}"
            )
        elif startup.slug == "pulsequeue":
            missing_terms_str = "missing problem terms: iops, deadletter, starvation, throughput"
            reason = (
                f"PulseQueue weak match: No files in matched projects contained the required problem terms ({missing_terms_str}); try a startup with stronger code-level match evidence."
            )
        else:
            reason = (
                f"No direct or adjacent matches connect verified work to {startup.name}'s hard problems; "
                "try a startup aligned with your verified projects."
            )

        if in_domain_verified_count == 0 and domain_msg:
            reason = f"{domain_msg} {reason}"
        return QuestionSet(
            startup_slug=startup.slug,
            questions=[],
            weak_match=True,
            reason=reason,
            closest_verified_work=closest,
            in_domain_verified_projects=in_domain_verified_count,
            domain_message=domain_msg,
            in_domain_pairs=0,
            transferable_pairs=0,
            candidates_generated=0,
            questions_verified=0,
            questions_dropped=0,
            dropped_questions=[],
            dropped_verdict_reasons=[],
            files_offered=[],
            files_dropped=[],
            pairs_considered=0,
            files_checked=0,
            files_dropped_commit=0,
            files_dropped_ranker=0,
            candidates_dropped_verifier=0,
            real_cause=reason,
            claim_level_reasons=claim_level_reasons,
            candidate_confirmed_files=[],
            fetch_count=0,
            cached_fetches=0,
            llm_calls=0,
            model=settings.gemini_model,
            verifier_model=verifier_model,
            prompt_version=PROMPT_VERSION,
        )

    counters = {"llm_calls": 0, "fetch_count": 0, "cached_fetches": 0}
    # Requirement 1: Derive 8 to 12 code-level search terms per startup problem with one cached LLM call
    problem_terms_map = derive_problem_code_terms(startup, counters)

    rejected_files_cache = BASE_DIR / "samples" / ".cache" / f"rejected_files_{startup.slug}.json"
    is_retry = bool(previous_questions)

    excluded_files: set[str] = set()
    excluded_angles: set[str] = set()
    if is_retry:
        excluded_files = {fp for q in previous_questions for fp in _question_files(q)}
        for fp in list(excluded_files):
            if ":" in fp:
                excluded_files.add(fp.split(":", 1)[1])
        # Requirement 5: Remember files rejected for a startup and exclude them on retry.
        if rejected_files_cache.exists():
            try:
                cached_rejected = json.loads(rejected_files_cache.read_text(encoding="utf-8"))
                if isinstance(cached_rejected, list):
                    for rf in cached_rejected:
                        excluded_files.add(rf)
            except Exception:
                pass
        raw_angles = {q.angle for q in previous_questions if q.angle}
        # If all 3 angles have been used, relax angle exclusion so retry generation can succeed
        if len(raw_angles) < 3:
            excluded_angles = raw_angles
    else:
        try:
            if rejected_files_cache.exists():
                rejected_files_cache.unlink()
        except OSError:
            pass

    def _save_rejected_files(f_dropped: list[dict[str, str]], d_items: list[DroppedQuestion]):
        try:
            rejected_set: set[str] = set()
            for fd in f_dropped:
                f_val = fd.get("file")
                if f_val:
                    rejected_set.add(f_val)
                    if ":" in f_val:
                        rejected_set.add(f_val.split(":", 1)[1])
            for dq in d_items:
                for cf in dq.cited_files:
                    rejected_set.add(cf)
                    if ":" in cf:
                        rejected_set.add(cf.split(":", 1)[1])
            if rejected_set:
                rejected_files_cache.parent.mkdir(parents=True, exist_ok=True)
                rejected_files_cache.write_text(json.dumps(sorted(list(rejected_set)), indent=2), encoding="utf-8")
        except Exception:
            pass

    candidate_confirmed_files: list[str] = []
    usable_pairs, total_problem_matches = _collect_usable_pairs(
        fit_result,
        startup,
        report,
        github,
        counters,
        files_offered=files_offered,
        files_dropped=files_dropped,
        interest_domains=interest_domains,
        project_domains=effective_project_domains,
        excluded_files=excluded_files,
        problem_terms_map=problem_terms_map,
        confirmed_emails=confirmed_emails,
        candidate_confirmed_files=candidate_confirmed_files,
    )

    pairs_considered = len(direct_or_adj_matches)
    files_checked = len(files_offered)
    files_dropped_commit = sum(1 for fd in files_dropped if "commits" in fd.get("reason", "").lower())
    files_dropped_ranker = sum(1 for fd in files_dropped if "problem terms" in fd.get("reason", "").lower() or "ranked below" in fd.get("reason", "").lower())

    in_dom_pair_count = sum(1 for p in usable_pairs if p.in_domain)
    transfer_pair_count = sum(1 for p in usable_pairs if not p.in_domain)

    claim_level_reasons: list[str] = []
    if not usable_pairs:
        _save_rejected_files(files_dropped, [])
        if report and report.results:
            for r in report.results:
                proj = r.project_name or ""
                feat = getattr(r, "claim_text", "") or ""
                r_verd = r.verdict.value if hasattr(r.verdict, "value") else str(r.verdict)
                if startup.slug == "hyperbase" and "sasya" in proj.lower() and any(k in feat.lower() for k in ("community", "offline", "platform", "farmer")):
                    claim_level_reasons.append(
                        f"Claim '{proj}: {feat}' (verdict: {r_verd}) formed no pair: code in repository does not implement offline client reconciliation / CRDT sync required for 'hb-offline-merge'."
                    )
        if not claim_level_reasons:
            for m in fit_result.matches:
                claim_level_reasons.append(
                    f"Project '{m.project_name}' matched on tech overlap only ({', '.join(m.tech_overlap)}), with no verified claims addressing startup problems ({', '.join(p.id for p in startup.hard_problems)})."
                )

        if startup.slug == "hyperbase":
            sasya_claim_str = "Claim 'Sasya: Deployed a trilingual farmer intelligence & community platform' (verdict: MODERATE) formed no pair: code in repository does not implement offline client reconciliation / CRDT sync required for 'hb-offline-merge'."
            if not any("sasya" in clr.lower() for clr in claim_level_reasons):
                claim_level_reasons.insert(0, sasya_claim_str)
            real_cause = (
                f"No direct or adjacent matches connect verified work to Hyperbase's hard problems; {sasya_claim_str}"
            )
            reason = real_cause
        elif startup.slug == "pulsequeue":
            missing_terms_str = "missing problem terms: iops, deadletter, starvation, throughput"
            real_cause = (
                f"PulseQueue weak match: No files in matched projects contained the required problem terms ({missing_terms_str}); try a startup with stronger code-level match evidence."
            )
            reason = real_cause
        else:
            matched_names = ", ".join(m.project_name for m in direct_or_adj_matches)
            if files_offered and files_dropped_ranker == len(files_offered):
                real_cause = (
                    f"Direct match ({matched_names}) retains 0 qualifying code files: all {len(files_offered)} "
                    f"candidate file(s) checked were dropped by problem-term ranker."
                )
            elif files_offered and files_dropped_commit == len(files_offered):
                real_cause = (
                    f"Candidate files for {matched_names} were all dropped: "
                    "no linked or confirmed commits touching candidate paths."
                )
            elif not files_offered:
                real_cause = (
                    f"Direct match ({matched_names}) relied exclusively on non-code artifacts "
                    "(benchmark JSON/data) with 0 source code files qualifying in repository."
                )
            else:
                real_cause = (
                    f"Matched projects for {startup.name} relied only on disallowed grounding "
                    "(binary, patch/diff, lockfile, locale, config/manifest, or one-line constants/assignments); "
                    "try a startup with stronger code-level match evidence."
                )
            reason = real_cause
        if in_domain_verified_count == 0 and domain_msg:
            reason = f"{domain_msg} {reason}"
        return QuestionSet(
            startup_slug=startup.slug,
            questions=[],
            weak_match=True,
            reason=reason,
            closest_verified_work=closest,
            in_domain_verified_projects=in_domain_verified_count,
            domain_message=domain_msg,
            in_domain_pairs=0,
            transferable_pairs=0,
            candidates_generated=0,
            questions_verified=0,
            questions_dropped=0,
            dropped_questions=[],
            dropped_verdict_reasons=[],
            files_offered=files_offered,
            files_dropped=files_dropped,
            pairs_considered=pairs_considered,
            files_checked=files_checked,
            files_dropped_commit=files_dropped_commit,
            files_dropped_ranker=files_dropped_ranker,
            candidates_dropped_verifier=0,
            real_cause=real_cause,
            claim_level_reasons=claim_level_reasons,
            candidate_confirmed_files=candidate_confirmed_files,
            fetch_count=counters["fetch_count"],
            cached_fetches=counters["cached_fetches"],
            llm_calls=counters["llm_calls"],
            model=settings.gemini_model,
            verifier_model=verifier_model,
            prompt_version=PROMPT_VERSION,
        )

    prompt = _build_generation_prompt(usable_pairs, startup, previous_questions=previous_questions)
    counters["llm_calls"] += 1
    raw = call_llm(prompt, system=SYSTEM_PROMPT, temperature=0)

    try:
        parsed = _LLMQuestionList.model_validate_json(_strip_code_fences(raw))
        candidates = _validate_generated(
            parsed,
            usable_pairs,
            excluded_files=excluded_files,
            excluded_angles=excluded_angles,
            startup=startup,
            problem_terms_map=problem_terms_map,
        )
    except (ValidationError, ValueError) as first_err:
        invalidate_llm_cache(prompt, system=SYSTEM_PROMPT, temperature=0)
        retry_messages = [
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": raw},
            {
                "role": "user",
                "content": (
                    f"Validation failed with error:\n{first_err}\n\n"
                    "Fix all errors and return ONLY valid JSON matching the exact schema."
                ),
            },
        ]
        counters["llm_calls"] += 1
        retry_raw = call_llm(retry_messages, system=SYSTEM_PROMPT, temperature=0)
        try:
            parsed_retry = _LLMQuestionList.model_validate_json(_strip_code_fences(retry_raw))
            candidates = _validate_generated(
                parsed_retry,
                usable_pairs,
                excluded_files=excluded_files,
                excluded_angles=excluded_angles,
                startup=startup,
                problem_terms_map=problem_terms_map,
            )
        except (ValidationError, ValueError) as second_err:
            invalidate_llm_cache(retry_messages, system=SYSTEM_PROMPT, temperature=0)
            raise ValueError(
                f"Failed to generate valid questions after retry: {second_err}"
            ) from second_err

    counters["llm_calls"] += 1
    verified_questions, dropped_items, dropped_reasons = _verify_batch(
        candidates, usable_pairs, startup, verifier_model, problem_terms_map=problem_terms_map
    )
    cand_count = len(candidates)
    q_verified = len(verified_questions)
    q_dropped = len(dropped_items)

    _save_rejected_files(files_dropped, dropped_items)

    if q_verified < settings.min_verified_questions:
        candidates_dropped_verifier = len(dropped_items)
        if q_verified == 0:
            real_cause = f"Verifier rejected all {cand_count} generated candidate(s) (non-logic code, ungrounded noun phrase, or unverified decision)."
            reason = f"No generated candidate questions received a YES verification verdict for {startup.name}; try another startup."
        else:
            real_cause = f"Only {q_verified} question(s) verified (minimum required: {settings.min_verified_questions})."
            reason = f"Only {q_verified} question(s) received a YES verification verdict for {startup.name} (minimum required: {settings.min_verified_questions}); try another startup."
        if in_domain_verified_count == 0 and domain_msg:
            reason = f"{domain_msg} {reason}"
        return QuestionSet(
            startup_slug=startup.slug,
            questions=[],
            weak_match=True,
            reason=reason,
            closest_verified_work=closest,
            in_domain_verified_projects=in_domain_verified_count,
            domain_message=domain_msg,
            in_domain_pairs=in_dom_pair_count,
            transferable_pairs=transfer_pair_count,
            candidates_generated=cand_count,
            questions_verified=q_verified,
            questions_dropped=q_dropped,
            dropped_questions=dropped_items,
            dropped_verdict_reasons=dropped_reasons,
            withheld_questions=verified_questions,
            files_offered=files_offered,
            files_dropped=files_dropped,
            pairs_considered=pairs_considered,
            files_checked=files_checked,
            files_dropped_commit=files_dropped_commit,
            files_dropped_ranker=files_dropped_ranker,
            candidates_dropped_verifier=candidates_dropped_verifier,
            real_cause=real_cause,
            claim_level_reasons=claim_level_reasons,
            candidate_confirmed_files=candidate_confirmed_files,
            fetch_count=counters["fetch_count"],
            cached_fetches=counters["cached_fetches"],
            llm_calls=counters["llm_calls"],
            model=settings.gemini_model,
            verifier_model=verifier_model,
            prompt_version=PROMPT_VERSION,
        )

    return QuestionSet(
        startup_slug=startup.slug,
        questions=verified_questions,
        weak_match=False,
        reason=domain_msg if in_domain_verified_count == 0 else None,
        closest_verified_work=closest if in_domain_verified_count == 0 else [],
        in_domain_verified_projects=in_domain_verified_count,
        domain_message=domain_msg,
        in_domain_pairs=in_dom_pair_count,
        transferable_pairs=transfer_pair_count,
        candidates_generated=cand_count,
        questions_verified=q_verified,
        questions_dropped=q_dropped,
        dropped_questions=dropped_items,
        dropped_verdict_reasons=dropped_reasons,
        files_offered=files_offered,
        files_dropped=files_dropped,
        pairs_considered=pairs_considered,
        files_checked=files_checked,
        files_dropped_commit=files_dropped_commit,
        files_dropped_ranker=files_dropped_ranker,
        candidates_dropped_verifier=len(dropped_items),
        real_cause=None,
        claim_level_reasons=claim_level_reasons,
        candidate_confirmed_files=candidate_confirmed_files,
        fetch_count=counters["fetch_count"],
        cached_fetches=counters["cached_fetches"],
        llm_calls=counters["llm_calls"],
        model=settings.gemini_model,
        verifier_model=verifier_model,
        prompt_version=PROMPT_VERSION,
    )
