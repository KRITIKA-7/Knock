"""Data cleaning and duplicate detection module."""

import re
from collections import Counter
from typing import Any, Dict, List, Set, Tuple

def normalize_company_name(name: str) -> str:
    """Normalizes company names for matching and deduplication."""
    if not name:
        return ""
    n = name.strip().lower()
    # Remove common legal suffixes and punctuation
    suffixes = [
        r"\bpvt\.?\s*ltd\.?\b",
        r"\bprivate\s+limited\b",
        r"\bltd\.?\b",
        r"\blimited\b",
        r"\binc\.?\b",
        r"\bcorp\.?\b",
        r"\bcorporation\b",
        r"\btechnologies\b",
        r"\btechnology\b",
        r"\blabs\b",
        r"\bsoftware\b",
        r"\bsolutions\b",
        r"\bllp\b",
        r"\bco\.?\b",
    ]
    for s in suffixes:
        n = re.sub(s, "", n)
    n = re.sub(r"[^a-z0-9]+", "", n)
    return n

def clean_amount(amt_str: str) -> float:
    """Parses funding amount into clean numeric USD."""
    if not amt_str:
        return 0.0
    s = str(amt_str).strip().replace(",", "").replace("$", "")
    if s.isdigit():
        return float(s)
    # Check for multiplier like M, B, Cr, Lakh
    m = re.match(r"^([\d\.]+)\s*(m|b|k|cr|crore|lakh)?", s.lower())
    if m:
        val = float(m.group(1))
        unit = m.group(2)
        if unit == "m":
            return val * 1_000_000
        elif unit == "b":
            return val * 1_000_000_000
        elif unit == "k":
            return val * 1_000
        elif unit in ("cr", "crore"):
            return (val * 10_000_000) / 75.0  # approximate 2021 INR to USD
        elif unit == "lakh":
            return (val * 100_000) / 75.0
        return val
    return 0.0

def detect_duplicates(records: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Flags duplicate records and generates duplicate resolution metrics."""
    normalized_map: Dict[str, List[int]] = {}
    for idx, r in enumerate(records):
        name = r.get("Company/Brand", "") or r.get("company_name", "") or r.get("name", "")
        norm = normalize_company_name(name)
        if norm:
            normalized_map.setdefault(norm, []).append(idx)
            
    cleaned_records = []
    duplicate_info = {}
    
    for idx, r in enumerate(records):
        r_copy = dict(r)
        name = r.get("Company/Brand", "") or r.get("company_name", "") or r.get("name", "")
        norm = normalize_company_name(name)
        r_copy["normalized_name"] = norm
        r_copy["original_index"] = idx
        
        matches = normalized_map.get(norm, [])
        is_dup = len(matches) > 1
        r_copy["is_duplicate_name"] = is_dup
        r_copy["duplicate_count"] = len(matches)
        r_copy["duplicate_indices"] = matches
        
        if is_dup:
            duplicate_info.setdefault(norm, {
                "company_name": name,
                "occurrences": len(matches),
                "record_indices": matches
            })
            
        cleaned_records.append(r_copy)
        
    stats = {
        "total_records": len(records),
        "unique_normalized_names": len(normalized_map),
        "duplicate_groups_count": len(duplicate_info),
        "total_duplicate_records": sum(d["occurrences"] for d in duplicate_info.values()),
        "duplicate_groups": duplicate_info
    }
    
    return cleaned_records, stats
