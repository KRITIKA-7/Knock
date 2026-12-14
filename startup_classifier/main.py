"""Main entry point for the Evidence-Based Startup Identification and Extraction Pipeline."""

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List

# Ensure project root is in sys.path
ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = ROOT.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from startup_classifier.config import settings
from startup_classifier.src.ingestion import inspect_dataset, load_raw_dataset
from startup_classifier.src.cleaning import detect_duplicates
from startup_classifier.src.enrichment import enrich_company_record
from startup_classifier.src.research import analyze_business_model
from startup_classifier.src.scoring import score_company
from startup_classifier.src.classification import classify_company
from startup_classifier.src.verification import verify_record_integrity
from startup_classifier.src.export import export_all_results

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(settings.LOGS_DIR / "pipeline.log", mode="w", encoding="utf-8")
    ]
)
logger = logging.getLogger("startup_classifier")

def run_pipeline() -> Dict[str, Any]:
    logger.info("Starting Evidence-Based Startup Identification Pipeline...")
    settings.CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)
    settings.LOGS_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Ingestion
    logger.info(f"Loading input dataset from {settings.INPUT_FILE}")
    raw_records = load_raw_dataset(settings.INPUT_FILE)
    quality_stats = inspect_dataset(raw_records)
    logger.info(f"Loaded {quality_stats['total_records']} total records across {len(quality_stats['columns'])} columns.")

    # 2. Cleaning & Duplicate Detection
    logger.info("Executing duplicate detection and normalization...")
    cleaned_records, dup_stats = detect_duplicates(raw_records)
    logger.info(f"Found {dup_stats['unique_normalized_names']} unique entities and {dup_stats['duplicate_groups_count']} duplicate groups.")

    # 3. Batch Processing (Batches of 100)
    batch_size = settings.BATCH_SIZE
    total_records = len(cleaned_records)
    processed_all: List[Dict[str, Any]] = []

    logger.info(f"Processing {total_records} records in batches of {batch_size}...")

    for i in range(0, total_records, batch_size):
        batch_num = (i // batch_size) + 1
        batch_slice = cleaned_records[i : i + batch_size]
        checkpoint_file = settings.CHECKPOINT_DIR / f"batch_{batch_num:02d}.json"

        # Check if batch checkpoint already exists
        if checkpoint_file.exists():
            logger.info(f"Loading existing checkpoint for Batch {batch_num} ({len(batch_slice)} records)...")
            batch_results = json.loads(checkpoint_file.read_text(encoding="utf-8"))
        else:
            logger.info(f"Executing Batch {batch_num} (Records {i+1} to {min(i+batch_size, total_records)})...")
            batch_results = []
            for raw in batch_slice:
                # 3a. Enrichment
                enriched = enrich_company_record(raw)
                
                # 3b. Research & Business Model Analysis
                research = analyze_business_model(enriched)
                
                # 3c. 100-Point Scoring
                score, breakdown = score_company(enriched, research)
                
                # 3d. Evidence & Classification
                classification_info = classify_company(enriched, research, score, breakdown)
                
                # 3e. Integrity Verification
                verification = verify_record_integrity({**enriched, **classification_info})
                
                # Merge into unified schema
                final_record = {
                    "record_id": raw.get("original_index", 0) + 1,
                    "company_name": enriched["company_name"],
                    "normalized_name": raw.get("normalized_name", ""),
                    "is_duplicate_name": raw.get("is_duplicate_name", False),
                    "duplicate_count": raw.get("duplicate_count", 1),
                    "official_website": enriched["official_website"],
                    "country": enriched["country"],
                    "headquarters": enriched["headquarters"],
                    "year_founded": enriched["year_founded"],
                    "industry": enriched["industry"],
                    "business_model": research["business_model"],
                    "business_description": enriched["business_description"],
                    "main_products_and_services": research["main_products_and_services"],
                    "scalability_indicator": research["scalability_indicator"],
                    "employee_count": enriched["employee_count"],
                    "funding_stage": enriched["funding_stage"],
                    "funding_amount_usd": enriched["funding_amount_usd"],
                    "known_investors": enriched["known_investors"],
                    "parent_company_or_ownership": enriched["parent_company_or_ownership"],
                    "market_presence": enriched["market_presence"],
                    "dpiit_recognition_status": enriched["dpiit_recognition_status"],
                    "classification": classification_info["classification"],
                    "total_score": classification_info["total_score"],
                    "confidence_level": classification_info["confidence_level"],
                    "evidence_supporting": classification_info["evidence_supporting"],
                    "evidence_against": classification_info["evidence_against"],
                    "missing_information": classification_info["missing_information"],
                    "reason_for_decision": classification_info["reason_for_decision"],
                    "source_urls": classification_info["source_urls"],
                    "verification_status": verification["verification_status"],
                }
                batch_results.append(final_record)
                
            # Save batch checkpoint
            checkpoint_file.write_text(json.dumps(batch_results, indent=2), encoding="utf-8")
            
        processed_all.extend(batch_results)

    logger.info(f"Completed processing of all {len(processed_all)} records.")

    # 4. Export Outputs
    logger.info("Generating Excel spreadsheets and research reports...")
    export_paths = export_all_results(processed_all, settings.OUTPUT_DIR, settings.REPORTS_DIR, dup_stats)
    
    logger.info("Pipeline executed successfully!")
    for name, p in export_paths.items():
        logger.info(f"  {name:25}: {p}")

    return {
        "total_processed": len(processed_all),
        "export_paths": export_paths,
        "quality_stats": quality_stats,
        "duplicate_stats": dup_stats,
    }

if __name__ == "__main__":
    run_pipeline()
