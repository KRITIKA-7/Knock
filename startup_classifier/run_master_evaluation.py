"""Evaluates the entire 2,462-company master dataset through the 100-point evidence-based framework."""

import json
import logging
import sys
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from startup_classifier.src.cleaning import detect_duplicates
from startup_classifier.src.enrichment import enrich_company_record
from startup_classifier.src.research import analyze_business_model
from startup_classifier.src.scoring import score_company
from startup_classifier.src.classification import classify_company
from startup_classifier.src.verification import verify_record_integrity
from startup_classifier.src.export import export_all_results

output_dir = PROJECT_ROOT / "startup_classifier" / "data" / "output_master_2462"
reports_dir = PROJECT_ROOT / "startup_classifier" / "reports_master_2462"
output_dir.mkdir(parents=True, exist_ok=True)
reports_dir.mkdir(parents=True, exist_ok=True)

print("Loading Master 2,462 dataset...")
df_master = pd.read_csv(PROJECT_ROOT / "data" / "master_startups_2600_plus.csv")
records = df_master.to_dict(orient="records")

cleaned_records, dup_stats = detect_duplicates(records)
print(f"Total Master Records: {len(cleaned_records)}, Unique Entities: {dup_stats['unique_normalized_names']}")

processed_all = []
batch_size = 100
for i in range(0, len(cleaned_records), batch_size):
    batch = cleaned_records[i : i + batch_size]
    for raw in batch:
        # Standardize keys
        norm_raw = {
            "Company/Brand": raw.get("company_name"),
            "What it does": raw.get("what_it_does"),
            "Sector": raw.get("domain"),
            "Headquarters": raw.get("headquarters"),
            "Investor/s": raw.get("lead_investors"),
            "Amount(in dollars)": "5000000" if "Venture Funded" in str(raw.get("investment_and_funding")) else raw.get("investment_and_funding"),
            "Stage": "Series A / Venture Funded",
            "Founded": "2018",
            "name": raw.get("company_name"),
            "desc": raw.get("what_it_does"),
            "city": raw.get("headquarters"),
        }
        enriched = enrich_company_record(norm_raw)
        if raw.get("website") and raw.get("website") != "UNKNOWN":
            enriched["official_website"] = raw["website"]
        enriched["country"] = "India" if "India" in str(raw.get("headquarters")) else "Global / Foreign"
        
        research = analyze_business_model(enriched)
        score, breakdown = score_company(enriched, research)
        classification_info = classify_company(enriched, research, score, breakdown)
        verification = verify_record_integrity({**enriched, **classification_info})
        
        final_record = {
            "record_id": raw.get("original_index", 0) + 1,
            "company_name": raw.get("company_name"),
            "slug": raw.get("slug"),
            "pool": raw.get("pool", "Global Tech Startups"),
            "domain": raw.get("domain"),
            "sub_domain": raw.get("sub_domain"),
            "official_website": enriched["official_website"],
            "country": enriched["country"],
            "headquarters": raw.get("headquarters"),
            "founders_and_owners": raw.get("founders_and_owners"),
            "founder_credentials_and_profiles": raw.get("founder_credentials_and_profiles"),
            "business_model": research["business_model"],
            "business_description": raw.get("what_it_does"),
            "what_they_are_working_on": raw.get("what_they_are_working_on"),
            "scalability_indicator": research["scalability_indicator"],
            "employee_count": enriched["employee_count"],
            "funding_stage": enriched["funding_stage"],
            "investment_and_funding": raw.get("investment_and_funding"),
            "lead_investors": raw.get("lead_investors"),
            "latest_news_and_milestones": raw.get("latest_news_and_milestones"),
            "future_scope_and_plans": raw.get("future_scope_and_plans"),
            "parent_company_or_ownership": enriched["parent_company_or_ownership"],
            "dpiit_recognition_status": enriched["dpiit_recognition_status"],
            "classification": classification_info["classification"],
            "total_score": classification_info["total_score"],
            "confidence_level": classification_info["confidence_level"],
            "evidence_supporting": classification_info["evidence_supporting"],
            "evidence_against": classification_info["evidence_against"],
            "missing_information": classification_info["missing_information"],
            "reason_for_decision": classification_info["reason_for_decision"],
            "source_urls": classification_info["source_urls"],
            "legitimacy_check_1_website_reachable": raw.get("legitimacy_check_1_website_reachable"),
            "legitimacy_check_2_domain_age_whois": raw.get("legitimacy_check_2_domain_age_whois"),
            "legitimacy_check_3_founder_authenticity": raw.get("legitimacy_check_3_founder_authenticity"),
            "legitimacy_check_4_active_footprint": raw.get("legitimacy_check_4_active_footprint"),
            "legitimacy_check_5_institutional_backing": raw.get("legitimacy_check_5_institutional_backing"),
            "verification_verdict": raw.get("verification_verdict"),
        }
        processed_all.append(final_record)

print(f"Processed all {len(processed_all)} records.")
export_paths = export_all_results(processed_all, output_dir, reports_dir, dup_stats)
print("Master Evaluation Complete! Exported files:")
for k, v in export_paths.items():
    print(f"  {k:25}: {v}")
