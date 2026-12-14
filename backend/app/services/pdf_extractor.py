from pathlib import Path
import re
import pdfplumber

NON_RESUME_REJECTION_PATTERNS = [
    (r"(?i)\b(confirmation\s+of\s+.*internship|internship\s+confirmation|internship\s+opportunity)\b", "internship confirmation letter"),
    (r"(?i)\b(head\s+of\s+department|to\s*,\s*\n\s*(the\s+)?(head|principal|director|dean|h\.?o\.?d\.?))\b", "academic correspondence letter"),
    (r"(?i)\b(dear\s+(sir|madam|mr\.|mrs\.|dr\.)|subject\s*:\s*(confirmation|internship|request|application))\b", "formal letter/application"),
    (r"(?i)\b(this\s+is\s+to\s+inform\s+you\s+that\s+our\s+company|is\s+offering\s+a\s+\d+[- ]day\s+internship)\b", "internship offer/intimation letter"),
    (r"(?i)\b(offer\s+letter|appointment\s+letter|relieving\s+letter|recommendation\s+letter|bonafide\s+certificate)\b", "institutional letter/certificate"),
    (r"(?i)\b(internship\s+report|project\s+report|industrial\s+training\s+report|field\s+work\s+report)\b", "academic/internship report"),
    (r"(?i)\b(submitted\s+in\s+partial\s+fulfillment|academic\s+year\s*\d{4}|\bsemester\s+grade|grade\s+card|mark\s*sheet|transcript)\b", "academic grade sheet/curriculum report"),
    (r"(?i)\b(tax\s+invoice|purchase\s+order|bill\s+to|shipping\s+address|payment\s+receipt)\b", "commercial invoice/receipt"),
]

CORE_RESUME_SECTION_PATTERNS = {
    "experience": [r"\bexperience\b", r"\bwork experience\b", r"\bemployment\b", r"\bwork history\b"],
    "projects": [r"\bprojects?\b", r"\btechnical projects\b", r"\bkey projects\b", r"\bpersonal projects\b"],
    "skills": [r"\bskills?\b", r"\btechnical skills\b", r"\btechnologies\b", r"\bcore competencies\b", r"\btech stack\b"],
    "education": [r"\beducation\b", r"\bacademics?\b", r"\bqualifications?\b", r"\bdegrees?\b"],
}

COMMON_TECH_INDICATORS = [
    r"\b(python|javascript|typescript|c\+\+|java|golang|rust|php|ruby|swift|kotlin|c#)\b",
    r"\b(react|next\.?js|vue|angular|node|express|fastapi|django|flask|spring|laravel)\b",
    r"\b(sql|postgres|mysql|sqlite|mongodb|redis|dynamodb|cassandra)\b",
    r"\b(git|github|docker|kubernetes|aws|gcp|azure|linux|ci/cd|rest\s*api|graphql)\b",
    r"\b(frontend|backend|full[- ]stack|software\s+engineer|developer|machine\s+learning|deep\s+learning)\b",
]

def validate_is_resume_text(text: str) -> tuple[bool, str]:
    """
    Validates that extracted text has the structural markers of a real technical resume.
    Rejects internship letters, reports, certificates, transcripts, invoices, and generic non-technical docs.
    Returns: (is_valid, error_reason)
    """
    stripped = (text or "").strip()
    if len(stripped) < 100:
        return (
            False,
            "Uploaded document has insufficient extractable text. Please provide a valid text-based technical resume PDF (not a scanned image, letter, or blank document).",
        )

    # 1. Non-resume rejection patterns (letters, institutional circulars, reports, certificates)
    for pat, desc in NON_RESUME_REJECTION_PATTERNS:
        if re.search(pat, stripped):
            return (
                False,
                f"Uploaded document appears to be a {desc}, not a candidate resume. Please upload a technical resume detailing your projects and software engineering experience.",
            )

    lowered = stripped.lower()

    # 2. Section detection: must have at least 2 distinct core sections
    matched_sections = set()
    for section_name, patterns in CORE_RESUME_SECTION_PATTERNS.items():
        for p in patterns:
            if re.search(p, lowered):
                matched_sections.add(section_name)
                break

    if len(matched_sections) < 2:
        return (
            False,
            "Uploaded file does not have the structure of a technical resume. A valid resume must contain standard sections such as Experience, Projects, Skills, and Education.",
        )

    # 3. Technical presence check: technical resume must mention some programming concepts or tools
    has_tech = any(re.search(p, lowered) for p in COMMON_TECH_INDICATORS)
    if not has_tech:
        return (
            False,
            "Uploaded document does not contain verifiable technical skills, programming languages, or software engineering projects.",
        )

    return (True, "")


def extract_text(pdf_path: str | Path) -> str:
    path = Path(pdf_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"PDF not found: {path}")

    pages = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text = page.extract_text()
            if text:
                pages.append(text.strip())

    result = "\n\n".join(pages).strip()
    if not result:
        raise ValueError(f"No extractable text found in {path}")
    return result
