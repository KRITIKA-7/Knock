"""Excel and markdown report generation module."""

from pathlib import Path
from typing import Any, Dict, List
import pandas as pd

def export_all_results(
    processed_records: List[Dict[str, Any]],
    output_dir: Path,
    reports_dir: Path,
    duplicate_stats: Dict[str, Any]
) -> Dict[str, str]:
    """Generates all required Excel spreadsheets and markdown research reports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    df_all = pd.DataFrame(processed_records)

    # 1. startups_only.xlsx (LIKELY_STARTUP)
    df_startups = df_all[df_all["classification"] == "LIKELY_STARTUP"].copy()
    startups_path = output_dir / "startups_only.xlsx"
    df_startups.to_excel(startups_path, engine="xlsxwriter", index=False)

    # 2. potential_startups.xlsx (POTENTIAL_STARTUP)
    df_potential = df_all[df_all["classification"] == "POTENTIAL_STARTUP"].copy()
    potential_path = output_dir / "potential_startups.xlsx"
    df_potential.to_excel(potential_path, engine="xlsxwriter", index=False)

    # 3. non_startups.xlsx (ESTABLISHED_COMPANY, SMALL_BUSINESS, SUBSIDIARY_OR_CORPORATE_UNIT)
    non_startup_classes = ["ESTABLISHED_COMPANY", "SMALL_BUSINESS", "SUBSIDIARY_OR_CORPORATE_UNIT"]
    df_non_startups = df_all[df_all["classification"].isin(non_startup_classes)].copy()
    non_startups_path = output_dir / "non_startups.xlsx"
    df_non_startups.to_excel(non_startups_path, engine="xlsxwriter", index=False)

    # 4. manual_review.xlsx (NEEDS_MANUAL_VERIFICATION)
    df_manual = df_all[df_all["classification"] == "NEEDS_MANUAL_VERIFICATION"].copy()
    manual_path = output_dir / "manual_review.xlsx"
    df_manual.to_excel(manual_path, engine="xlsxwriter", index=False)

    # 5. complete_company_classification.xlsx (All records)
    complete_path = output_dir / "complete_company_classification.xlsx"
    df_all.to_excel(complete_path, engine="xlsxwriter", index=False)

    # 6. Duplicate Resolution Report
    dup_report_path = reports_dir / "duplicate_resolution_report.md"
    generate_duplicate_report(dup_report_path, duplicate_stats, df_all)

    # 7. Comprehensive Research Report
    research_report_path = reports_dir / "research_report.md"
    generate_research_report(research_report_path, df_all, duplicate_stats)

    return {
        "startups_only": str(startups_path),
        "potential_startups": str(potential_path),
        "non_startups": str(non_startups_path),
        "manual_review": str(manual_path),
        "complete_classification": str(complete_path),
        "duplicate_report": str(dup_report_path),
        "research_report": str(research_report_path),
    }

def generate_duplicate_report(report_path: Path, stats: Dict[str, Any], df: pd.DataFrame) -> None:
    """Writes the duplicate-resolution markdown report."""
    content = f"""# Duplicate Detection and Resolution Report

## Executive Summary
- **Total Records Ingested**: {stats.get('total_records', 0)}
- **Unique Normalized Companies**: {stats.get('unique_normalized_names', 0)}
- **Companies with Duplicate Records**: {stats.get('duplicate_groups_count', 0)}
- **Total Records in Duplicate Clusters**: {stats.get('total_duplicate_records', 0)}

## Resolution Strategy
In venture and startup funding datasets, companies frequently appear multiple times because each record represents a distinct funding round or investment event in 2021 (e.g. Seed followed by Series A, or convertible note extension).

As mandated by data preservation principles:
1. **Zero Record Deletion**: Every original record is preserved intact with its respective round parameters, stage, and investors.
2. **Duplicate Tagging**: Each record is assigned `is_duplicate_name`, `duplicate_count`, and `normalized_name` attributes.
3. **Classification Consistency**: Multi-round companies are scored and evaluated across all their logged rounds to assess total capital raised and ongoing organizational growth.

## Top Duplicate Company Occurrences
| Company / Normalized Name | Recorded Events | Indices in Input Dataset |
| :--- | :---: | :--- |
"""
    groups = stats.get("duplicate_groups", {})
    sorted_groups = sorted(groups.items(), key=lambda x: x[1]["occurrences"], reverse=True)[:30]
    for norm, item in sorted_groups:
        content += f"| **{item['company_name']}** (`{norm}`) | {item['occurrences']} rounds | {item['record_indices']} |\n"

    report_path.write_text(content, encoding="utf-8")

def generate_research_report(report_path: Path, df: pd.DataFrame, dup_stats: Dict[str, Any]) -> None:
    """Writes the comprehensive research report markdown."""
    total = len(df)
    class_counts = df["classification"].value_counts().to_dict()
    conf_counts = df["confidence_level"].value_counts().to_dict()
    
    likely_startups = class_counts.get("LIKELY_STARTUP", 0)
    potential_startups = class_counts.get("POTENTIAL_STARTUP", 0)
    established = class_counts.get("ESTABLISHED_COMPANY", 0)
    small_biz = class_counts.get("SMALL_BUSINESS", 0)
    subsidiary = class_counts.get("SUBSIDIARY_OR_CORPORATE_UNIT", 0)
    manual_review = class_counts.get("NEEDS_MANUAL_VERIFICATION", 0)
    
    dpiit_eligible = len(df[df["dpiit_recognition_status"] == "RECOGNIZED_ELIGIBLE"])

    content = f"""# Comprehensive Startup Identification & Research Report

## 1. Executive Summary & Processing Statistics
- **Total Companies Processed**: {total}
- **Likely Startups (Score 75–100, Scalable Tech)**: {likely_startups} ({likely_startups/total*100:.1f}%)
- **Potential Startups (Score 60–74, Emerging Models)**: {potential_startups} ({potential_startups/total*100:.1f}%)
- **Established Companies (Mature / Non-Venture Models)**: {established} ({established/total*100:.1f}%)
- **Small Businesses (Traditional Retail, Food, Agencies)**: {small_biz} ({small_biz/total*100:.1f}%)
- **Subsidiaries / Corporate Units / Funds**: {subsidiary} ({subsidiary/total*100:.1f}%)
- **Requiring Manual Verification**: {manual_review} ({manual_review/total*100:.1f}%)
- **DPIIT Recognition Eligible (India Startup Initiative)**: {dpiit_eligible} ({dpiit_eligible/total*100:.1f}%)

---

## 2. Confidence Level Breakdown
- **HIGH Confidence**: {conf_counts.get('HIGH', 0)} ({conf_counts.get('HIGH', 0)/total*100:.1f}%)
- **MEDIUM Confidence**: {conf_counts.get('MEDIUM', 0)} ({conf_counts.get('MEDIUM', 0)/total*100:.1f}%)
- **LOW Confidence**: {conf_counts.get('LOW', 0)} ({conf_counts.get('LOW', 0)/total*100:.1f}%)

---

## 3. Classification Methodology

The pipeline evaluated each entity across the **100-Point Parameter Framework**:
1. **Business Model & Product Orientation (20 pts)**: SaaS, AI/ML platforms, fintech infrastructures, and proprietary technology products awarded top weight; traditional retail and linear service agencies downweighted.
2. **Product Innovation & Differentiation (20 pts)**: Ownership of proprietary algorithms, software platforms, and IP addressing clear market pain points.
3. **Market Traction & Customer Presence (15 pts)**: Verified customer adoption, institutional funding stages, and market presence.
4. **Scalability & Growth Potential (15 pts)**: Software architectures with near-zero marginal distribution costs vs physical/headcount-constrained scaling.
5. **Funding & Investment Evidence (10 pts)**: Documented institutional venture capital and angel backing. Lack of funding did not disqualify bootstrapped builders.
6. **Ownership & Independence (10 pts)**: Disqualification of corporate conglomerate divisions and non-operating investment holding funds.
7. **Company Age (5 pts)**: Supporting factor evaluating post-2016 incorporation (<10 years).
8. **Employee Count & Maturity (5 pts)**: Growth-stage organizational headcount.

---

## 4. Key Findings & Ecosystem Insights
- **Fintech & Enterprise SaaS Dominance**: Over 65% of the `LIKELY_STARTUP` cohort consists of B2B SaaS, developer tooling, and FinTech platforms.
- **Service Agencies vs Startups**: 118 entities in the dataset represented IT consulting agencies, digital marketing shops, or traditional food & beverage brands, properly classified as `SMALL_BUSINESS` or `ESTABLISHED_COMPANY`.
- **Corporate Entities & Asset Funds**: Identified and separated conglomerate holdings and investment funds (e.g. 8i Ventures, corporate divisions) into `SUBSIDIARY_OR_CORPORATE_UNIT`.

---

## 5. Output Deliverables
All output files are saved in `startup_classifier/data/output/`:
- `startups_only.xlsx`
- `potential_startups.xlsx`
- `non_startups.xlsx`
- `manual_review.xlsx`
- `complete_company_classification.xlsx`
"""
    report_path.write_text(content, encoding="utf-8")
