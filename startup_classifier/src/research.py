"""Research and business model inference module."""

import re
from typing import Any, Dict

def analyze_business_model(enriched: Dict[str, Any]) -> Dict[str, Any]:
    """Evaluates business model, proprietary innovation, and scalability indicators."""
    text = (
        enriched.get("company_name", "") + " " +
        enriched.get("industry", "") + " " +
        enriched.get("business_description", "")
    ).lower()

    # Business Model Classification
    model_type = "Traditional / General Business"
    is_saas = False
    is_aiml = False
    is_fintech = False
    is_marketplace = False
    is_tech_product = False
    is_tech_enabled = False
    is_service_agency = False
    is_traditional_retail = False
    is_financial_fund = False

    if any(k in text for k in ["saas", "software as a service", "b2b software", "cloud platform"]):
        model_type = "SaaS (Software-as-a-Service)"
        is_saas = True
    elif any(k in text for k in ["ai", "artificial intelligence", "machine learning", "deep learning", "nlp", "computer vision"]):
        model_type = "AI/ML Product Platform"
        is_aiml = True
    elif any(k in text for k in ["fintech", "payment", "banking", "lending", "credit card", "neobank", "wallet"]):
        model_type = "FinTech Platform"
        is_fintech = True
    elif any(k in text for k in ["marketplace", "e-commerce marketplace", "aggregator", "on-demand"]):
        model_type = "Digital Marketplace / Aggregator"
        is_marketplace = True
    elif any(k in text for k in ["software", "platform", "app", "mobile application", "portal", "operating system"]):
        model_type = "Proprietary Software Platform"
        is_tech_product = True
    elif any(k in text for k in ["consulting", "services agency", "outsourcing", "digital marketing agency", "bpo", "staffing"]):
        model_type = "Consulting / IT Outsourcing Services"
        is_service_agency = True
    elif any(k in text for k in ["restaurant", "cafe", "apparel brand", "clothing", "furniture manufacturing", "beverages", "tea brand"]):
        model_type = "Traditional Retail / Food & Beverages"
        is_traditional_retail = True
    elif any(k in text for k in ["fund", "venture capital", "wealth management fund", "private equity"]):
        model_type = "Asset Management / Investment Fund"
        is_financial_fund = True
    elif any(k in text for k in ["tech-enabled", "delivery fleet", "supply chain network", "logistics"]):
        model_type = "Technology-Enabled Services"
        is_tech_enabled = True

    # Product Innovation & Differentiation
    has_proprietary_product = (
        is_saas or is_aiml or is_fintech or is_marketplace or is_tech_product or
        any(k in text for k in ["proprietary", "patented", "algorithm", "deep-tech", "cloud-native", "automated"])
    )
    
    # Scalability Indicator
    scalability_type = "MODERATE"
    if is_saas or is_aiml or is_fintech or is_marketplace or is_tech_product:
        scalability_type = "HIGH_SOFTWARE_SCALABILITY (Near-zero marginal cost per additional user)"
    elif is_tech_enabled:
        scalability_type = "MODERATE_HYBRID (Digital network effects with physical fulfillment constraints)"
    elif is_service_agency or is_traditional_retail or is_financial_fund:
        scalability_type = "LOW_LINEAR (Revenue growth requires proportional head-count or physical capex)"

    # Main products and services synthesis
    main_products = f"Platform offering {enriched.get('industry', 'technology')} solutions for Indian and global enterprises/consumers."
    if is_saas or is_tech_product:
        main_products = f"Proprietary B2B software and digital workflow tools in {enriched.get('industry', 'enterprise tech')}."
    elif is_fintech:
        main_products = "Digital payment gateway, credit infrastructure, or wealth management platform."
    elif is_aiml:
        main_products = "Automated AI/ML analytics, predictive algorithms, or conversational AI platform."

    return {
        "business_model": model_type,
        "main_products_and_services": main_products,
        "has_proprietary_product": has_proprietary_product,
        "scalability_indicator": scalability_type,
        "is_service_agency": is_service_agency,
        "is_traditional_retail": is_traditional_retail,
        "is_financial_fund": is_financial_fund,
    }
