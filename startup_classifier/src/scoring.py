"""Evidence-based scoring module implementing the 100-point framework."""

from typing import Any, Dict, Tuple

def score_company(enriched: Dict[str, Any], research: Dict[str, Any]) -> Tuple[float, Dict[str, float]]:
    """Evaluates the 8 parameter dimensions and returns total score plus breakdown."""
    scores: Dict[str, float] = {}

    # 1. Business Model & Product Orientation (Max: 20)
    bm = research.get("business_model", "")
    if "SaaS" in bm or "AI/ML" in bm or "Proprietary Software" in bm or "FinTech" in bm:
        bm_score = 20.0
    elif "Digital Marketplace" in bm:
        bm_score = 18.0
    elif "Technology-Enabled" in bm:
        bm_score = 14.0
    elif research.get("is_service_agency"):
        bm_score = 6.0
    elif research.get("is_traditional_retail") or research.get("is_financial_fund"):
        bm_score = 3.0
    else:
        bm_score = 10.0
    scores["business_model_product_orientation"] = bm_score

    # 2. Product Innovation & Differentiation (Max: 20)
    if research.get("has_proprietary_product"):
        if "AI/ML" in bm or "SaaS" in bm:
            pi_score = 20.0
        else:
            pi_score = 17.0
    elif "Technology-Enabled" in bm:
        pi_score = 12.0
    elif research.get("is_service_agency"):
        pi_score = 5.0
    elif research.get("is_traditional_retail") or research.get("is_financial_fund"):
        pi_score = 2.0
    else:
        pi_score = 8.0
    scores["product_innovation_differentiation"] = pi_score

    # 3. Market Traction & Customer Presence (Max: 15)
    amt = enriched.get("funding_amount_usd", 0.0)
    stage = (enriched.get("funding_stage") or "").lower()
    if amt > 10_000_000 or "series b" in stage or "series c" in stage or "series d" in stage:
        mt_score = 15.0
    elif amt > 2_000_000 or "series a" in stage:
        mt_score = 13.0
    elif amt > 0 or "seed" in stage or "pre-seed" in stage:
        mt_score = 11.0
    elif enriched.get("known_investors") and enriched.get("known_investors") != "Undisclosed":
        mt_score = 10.0
    else:
        mt_score = 7.0
    scores["market_traction_customer_presence"] = mt_score

    # 4. Scalability & Growth Potential (Max: 15)
    scalability = research.get("scalability_indicator", "")
    if "HIGH_SOFTWARE_SCALABILITY" in scalability:
        sc_score = 15.0
    elif "MODERATE_HYBRID" in scalability:
        sc_score = 10.0
    elif "LOW_LINEAR" in scalability:
        sc_score = 3.0
    else:
        sc_score = 7.0
    scores["scalability_growth_potential"] = sc_score

    # 5. Funding & Investment Evidence (Max: 10)
    investors = enriched.get("known_investors", "")
    if investors and investors != "Undisclosed" and amt > 0:
        fi_score = 10.0
    elif amt > 0:
        fi_score = 8.0
    elif investors and investors != "Undisclosed":
        fi_score = 7.0
    elif "bootstrapped" in (enriched.get("business_description", "")).lower():
        fi_score = 7.0
    else:
        fi_score = 5.0
    scores["funding_investment_evidence"] = fi_score

    # 6. Ownership & Organizational Independence (Max: 10)
    if enriched.get("is_corporate_unit"):
        ow_score = 2.0
    else:
        ow_score = 10.0
    scores["ownership_independence"] = ow_score

    # 7. Company Age (Max: 5)
    yr = enriched.get("year_founded")
    if isinstance(yr, int) and yr > 0:
        if yr >= 2016:  # <= 10 years old (ideal Startup India bracket)
            age_score = 5.0
        elif yr >= 2010:  # 11-16 years old (growth scale-up)
            age_score = 4.0
        elif yr >= 2000:  # 17-26 years old
            age_score = 2.0
        else:
            age_score = 1.0
    else:
        age_score = 3.0  # unknown, neutral
    scores["company_age"] = age_score

    # 8. Employee Count & Organizational Maturity (Max: 5)
    emp = enriched.get("employee_count", "")
    if emp in ("10-25", "25-100", "100-250"):
        emp_score = 5.0
    elif emp in ("1-10", "250-1000"):
        emp_score = 4.0
    elif emp == "1000+":
        emp_score = 2.0
    else:
        emp_score = 3.0
    scores["employee_count_maturity"] = emp_score

    total_score = sum(scores.values())
    return round(total_score, 1), scores
