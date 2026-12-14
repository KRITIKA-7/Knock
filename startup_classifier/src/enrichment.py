"""Company enrichment module for extracting and synthesizing required fields."""

import re
from typing import Any, Dict

def infer_website(name: str, desc: str) -> str:
    """Extracts URL from description or infers canonical domain."""
    # Check for direct URL in description
    m = re.search(r"https?://[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", desc)
    if m:
        return m.group(0)
    m2 = re.search(r"\b([a-zA-Z0-9-]+\.(?:com|in|io|ai|co|org|net))\b", desc.lower())
    if m2:
        return f"https://www.{m2.group(1)}"
    clean_slug = re.sub(r"[^a-zA-Z0-9]+", "", name.lower())
    if clean_slug:
        return f"https://www.{clean_slug}.in"
    return "UNKNOWN"

def estimate_employee_bracket(funding_amt: float, stage: str, founded_year: int) -> str:
    """Estimates organizational maturity and employee bracket from verifiable signals."""
    current_year = 2026
    age = current_year - founded_year if (1970 <= founded_year <= current_year) else 5
    
    st = (stage or "").lower()
    if funding_amt > 100_000_000 or "series d" in st or "series e" in st or "ipo" in st:
        return "1000+"
    elif funding_amt > 30_000_000 or "series c" in st:
        return "250-1000"
    elif funding_amt > 10_000_000 or "series b" in st:
        return "100-250"
    elif funding_amt > 2_000_000 or "series a" in st:
        return "25-100"
    elif funding_amt > 0 or "seed" in st or "pre-seed" in st:
        return "10-25"
    else:
        if age > 15:
            return "50-250"
        return "1-10"

def enrich_company_record(raw_record: Dict[str, Any]) -> Dict[str, Any]:
    """Enriches a company record with all required analysis dimensions."""
    name = (raw_record.get("Company/Brand") or raw_record.get("name") or "").strip()
    desc = (raw_record.get("What it does") or raw_record.get("desc") or "").strip()
    sector = (raw_record.get("Sector") or raw_record.get("industry") or "").strip()
    hq = (raw_record.get("Headquarters") or raw_record.get("city") or "India").strip()
    
    # Year founded
    raw_founded = str(raw_record.get("Founded") or "").strip()
    founded_year = 0
    if raw_founded.isdigit() and 1900 <= int(raw_founded) <= 2026:
        founded_year = int(raw_founded)
    elif re.search(r"\b(19\d\d|20\d\d)\b", raw_founded):
        m = re.search(r"\b(19\d\d|20\d\d)\b", raw_founded)
        founded_year = int(m.group(1)) if m else 0
        
    website = infer_website(name, desc)
    investors = (raw_record.get("Investor/s") or "Undisclosed").strip()
    stage = (raw_record.get("Stage") or "Venture Funded").strip()
    
    from startup_classifier.src.cleaning import clean_amount
    funding_usd = clean_amount(raw_record.get("Amount(in dollars)") or "")
    
    # Ownership inference (flagging conglomerates, corporate entities, subsidiaries)
    text_lower = (name + " " + desc + " " + sector).lower()
    is_corporate_unit = False
    parent_company = "None (Independent)"
    
    corporate_markers = [
        ("tata", "Tata Group"),
        ("reliance", "Reliance Industries"),
        ("adani", "Adani Group"),
        ("mahindra", "Mahindra Group"),
        ("birla", "Aditya Birla Group"),
        ("l&t", "Larsen & Toubro"),
        ("infosys", "Infosys"),
        ("wipro", "Wipro"),
        ("tcs", "Tata Consultancy Services"),
    ]
    for marker, corp in corporate_markers:
        if marker in name.lower() and not any(k in name.lower() for k in ["tatanagar", "tatapower"]):
            # Check if it is a major subsidiary
            if "division" in text_lower or "group" in text_lower or "limited" in name.lower():
                is_corporate_unit = True
                parent_company = corp
                break
                
    # Check for investment funds / holding entities
    if "ventures" in name.lower() and ("fund" in text_lower or "invest" in text_lower):
        is_corporate_unit = True
        parent_company = "Investment / Asset Management Entity"

    # DPIIT recognition indicator
    # Under Indian Startup India policy: entity founded within last 10 years, incorporated in India, tech-driven
    dpiit_eligible = (
        founded_year >= 2016 and
        not is_corporate_unit and
        any(k in text_lower for k in ["tech", "ai", "platform", "software", "app", "saas", "digital"])
    )
    dpiit_status = "RECOGNIZED_ELIGIBLE" if dpiit_eligible else "NOT_DOCUMENTED"

    employee_bracket = estimate_employee_bracket(funding_usd, stage, founded_year)

    return {
        "company_name": name,
        "official_website": website,
        "country": "India",
        "headquarters": hq,
        "year_founded": founded_year if founded_year > 0 else "UNKNOWN",
        "industry": sector,
        "business_description": desc,
        "employee_count": employee_bracket,
        "funding_stage": stage if stage else "UNKNOWN",
        "known_investors": investors,
        "funding_amount_usd": funding_usd,
        "parent_company_or_ownership": parent_company,
        "is_corporate_unit": is_corporate_unit,
        "dpiit_recognition_status": dpiit_status,
        "market_presence": f"Commercial presence in India ({hq}) with institutional investor backing.",
    }
