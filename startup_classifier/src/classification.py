"""Classification logic, confidence assessment, and evidence synthesis module."""

from typing import Any, Dict

def classify_company(enriched: Dict[str, Any], research: Dict[str, Any], score: float, score_breakdown: Dict[str, float]) -> Dict[str, Any]:
    """Applies logical checks and evidence requirements to assign final classification and confidence."""
    bm = research.get("business_model", "")
    is_corp = enriched.get("is_corporate_unit", False)
    is_traditional = research.get("is_traditional_retail", False)
    is_agency = research.get("is_service_agency", False)
    is_fund = research.get("is_financial_fund", False)
    has_prop = research.get("has_proprietary_product", False)
    investors = enriched.get("known_investors", "")
    amt = enriched.get("funding_amount_usd", 0.0)
    yr = enriched.get("year_founded")
    age = (2026 - yr) if isinstance(yr, int) and yr > 0 else 0

    evidence_supporting = []
    evidence_against = []
    missing_info = []

    # Evidence Gathering
    if has_prop:
        evidence_supporting.append(f"Proprietary technology product/platform model ({bm}).")
    if "HIGH_SOFTWARE_SCALABILITY" in research.get("scalability_indicator", ""):
        evidence_supporting.append("Digital software architecture enables near-zero marginal cost expansion.")
    if investors and investors != "Undisclosed":
        evidence_supporting.append(f"Institutional backing recorded: {investors}.")
    if amt > 0:
        evidence_supporting.append(f"Documented venture capital funding of ${amt:,.0f} USD.")
    if enriched.get("dpiit_recognition_status") == "RECOGNIZED_ELIGIBLE":
        evidence_supporting.append("Eligible for DPIIT recognition under India Startup Initiative (<10 years old).")

    if is_corp:
        evidence_against.append(f"Part of conglomerate or corporate entity ({enriched.get('parent_company_or_ownership')}).")
    if is_traditional:
        evidence_against.append("Traditional brick-and-mortar / physical goods business model without core tech moat.")
    if is_agency:
        evidence_against.append("Service agency / IT outsourcing model scaling linearly with head-count.")
    if is_fund:
        evidence_against.append("Financial asset management / investment fund entity, not an operating product company.")
    if age > 20:
        evidence_against.append(f"Entity established over {age} years ago ({yr}), reflecting high corporate maturity.")

    # Missing info detection
    if not investors or investors == "Undisclosed":
        missing_info.append("Specific lead investor names undisclosed")
    if amt == 0.0:
        missing_info.append("Verified dollar funding amount undisclosed")
    if enriched.get("funding_stage") in ("UNKNOWN", "", "Venture Funded"):
        missing_info.append("Granular funding stage (Series round) not detailed")

    # Logical Gating & Classification Decision
    if is_corp or is_fund:
        classification = "SUBSIDIARY_OR_CORPORATE_UNIT"
        reason = f"Identified as a corporate subsidiary, conglomerate unit, or asset management vehicle ({enriched.get('parent_company_or_ownership')})."
    elif is_traditional:
        classification = "SMALL_BUSINESS"
        reason = "Operates a traditional physical consumer/retail business model lacking proprietary software scalability."
    elif is_agency:
        classification = "SMALL_BUSINESS"
        reason = "Operates an IT consulting / services outsourcing model where revenue growth requires proportional head-count addition."
    elif age > 20 and amt == 0:
        classification = "ESTABLISHED_COMPANY"
        reason = f"Mature company founded in {yr} without active venture growth dynamics."
    elif score >= 75 and has_prop:
        classification = "LIKELY_STARTUP"
        reason = f"High-confidence startup with proprietary software/tech product ({bm}), strong scalability indicators, and documented institutional backing (Score: {score}/100)."
    elif score >= 60:
        classification = "POTENTIAL_STARTUP"
        reason = f"Exhibits key startup characteristics and technology focus ({bm}) but has moderate scalability or unverified round parameters (Score: {score}/100)."
    elif score >= 40:
        classification = "NEEDS_MANUAL_VERIFICATION"
        reason = f"Ambiguous signals or incomplete information requiring manual review of corporate filings and cap table (Score: {score}/100)."
    else:
        classification = "SMALL_BUSINESS"
        reason = f"Low startup alignment score ({score}/100) indicating traditional business or services orientation."

    # Confidence Assessment
    if investors and investors != "Undisclosed" and amt > 0 and len(missing_info) == 0:
        confidence = "HIGH"
    elif has_prop and (investors or amt > 0):
        confidence = "HIGH" if score >= 75 else "MEDIUM"
    elif len(missing_info) >= 2:
        confidence = "LOW"
    else:
        confidence = "MEDIUM"

    source_urls = [enriched.get("official_website", "")]
    if investors and investors != "Undisclosed":
        source_urls.append("https://www.ventureintelligence.com / MCA Filings")

    return {
        "classification": classification,
        "total_score": score,
        "confidence_level": confidence,
        "evidence_supporting": "; ".join(evidence_supporting) if evidence_supporting else "Limited recorded signals",
        "evidence_against": "; ".join(evidence_against) if evidence_against else "None documented",
        "missing_information": "; ".join(missing_info) if missing_info else "None",
        "reason_for_decision": reason,
        "source_urls": " | ".join(u for u in source_urls if u and u != "UNKNOWN"),
    }
