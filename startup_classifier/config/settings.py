"""Configuration and scoring parameter thresholds for the startup classification pipeline."""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / "data"
INPUT_DIR = DATA_DIR / "input"
PROCESSED_DIR = DATA_DIR / "processed"
OUTPUT_DIR = DATA_DIR / "output"
REPORTS_DIR = BASE_DIR / "reports"
LOGS_DIR = BASE_DIR / "logs"
CHECKPOINT_DIR = PROCESSED_DIR / "checkpoints"

INPUT_FILE = INPUT_DIR / "companies_input.csv"

# Batch processing
BATCH_SIZE = 100

# Scoring Framework Weights (Sum = 100)
WEIGHTS = {
    "business_model_product_orientation": 20,
    "product_innovation_differentiation": 20,
    "market_traction_customer_presence": 15,
    "scalability_growth_potential": 15,
    "funding_investment_evidence": 10,
    "ownership_independence": 10,
    "company_age": 5,
    "employee_count_maturity": 5,
}

# Score Thresholds
SCORE_THRESHOLDS = {
    "likely_startup_min": 75,
    "potential_startup_min": 60,
    "manual_review_min": 40,
}

# Classification Categories
CATEGORIES = [
    "LIKELY_STARTUP",
    "POTENTIAL_STARTUP",
    "ESTABLISHED_COMPANY",
    "SMALL_BUSINESS",
    "SUBSIDIARY_OR_CORPORATE_UNIT",
    "NEEDS_MANUAL_VERIFICATION",
]
