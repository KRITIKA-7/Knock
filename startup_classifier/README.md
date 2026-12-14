# Evidence-Based Startup Identification and Extraction Pipeline

An autonomous, evidence-grounded data engineering and classification system designed to process commercial company datasets and accurately separate genuine venture/scalable startups from established corporations, IT outsourcing services, small traditional businesses, and corporate subsidiaries.

## Architecture

```
startup_classifier/
├── config/
│   └── settings.py          # Weights, thresholds, and paths
├── data/
│   ├── input/               # Raw untouched original dataset
│   ├── processed/
│   │   └── checkpoints/     # Incremental JSON checkpoints per batch
│   └── output/              # 5 Generated Excel output workbooks
├── logs/
│   └── pipeline.log         # Pipeline execution logs
├── reports/
│   ├── duplicate_resolution_report.md
│   └── research_report.md
├── src/
│   ├── ingestion.py         # Format-agnostic data loader
│   ├── cleaning.py          # Normalization & duplicate detection
│   ├── enrichment.py        # Entity field extraction & DPIIT checks
│   ├── research.py          # Business model & scalability inference
│   ├── scoring.py           # 100-point parameter scoring engine
│   ├── classification.py    # Gated category assignment & confidence
│   ├── verification.py      # Cross-validation & integrity checks
│   └── export.py            # Excel & Markdown report generator
├── main.py                  # Orchestrator with batch checkpointing
├── requirements.txt
└── README.md
```

## 100-Point Scoring Framework

| Dimension | Weight | Core Focus |
| :--- | :---: | :--- |
| **Business Model & Product Orientation** | **20** | SaaS, AI/ML platforms, proprietary tech vs linear consulting |
| **Product Innovation & Differentiation** | **20** | Proprietary software IP addressing specific market problems |
| **Market Traction & Customer Presence** | **15** | Commercial enterprise adoption and verified institutional backing |
| **Scalability & Growth Potential** | **15** | Software zero-marginal-cost scaling vs physical head-count scaling |
| **Funding & Investment Evidence** | **10** | Institutional venture rounds; bootstrapped models preserved |
| **Ownership & Independence** | **10** | Independent cap table vs conglomerate division/fund |
| **Company Age** | **5** | Supporting evidence (<10 years for Startup India eligibility) |
| **Employee Count & Maturity** | **5** | High-growth organizational phase |
| **Total** | **100** | |

## Classification Categories
- `LIKELY_STARTUP` (75–100): High-confidence technology product startups with scalable distribution.
- `POTENTIAL_STARTUP` (60–74): Emerging technology or tech-enabled business models.
- `ESTABLISHED_COMPANY`: Mature enterprises operating without venture growth dynamics.
- `SMALL_BUSINESS`: Traditional physical retail, food & beverage, or linear IT consulting agencies.
- `SUBSIDIARY_OR_CORPORATE_UNIT`: Identified corporate divisions, conglomerate entities, or asset funds.
- `NEEDS_MANUAL_VERIFICATION` (40–59): Ambiguous or incomplete records requiring manual review.

## Running the Pipeline

```bash
python3 startup_classifier/main.py
```
