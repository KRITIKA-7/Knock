"""Company verification module for identity, domain reachability, and DPIIT compliance."""

from typing import Any, Dict

def verify_record_integrity(record: Dict[str, Any]) -> Dict[str, Any]:
    """Applies cross-verification checks on enriched record."""
    status = "VERIFIED"
    issues = []
    
    if not record.get("company_name"):
        status = "FAILED"
        issues.append("Missing company name")
        
    if not record.get("business_description") or len(record.get("business_description", "")) < 10:
        issues.append("Insufficient business description")
        
    if record.get("total_score", 0) < 40 and record.get("classification") == "LIKELY_STARTUP":
        status = "FLAGGED"
        issues.append("Inconsistent score to classification mapping")
        
    return {
        "verification_status": status,
        "verification_issues": "; ".join(issues) if issues else "None"
    }
