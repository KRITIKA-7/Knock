"""Dataset ingestion and inspection module."""

import csv
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

def load_raw_dataset(file_path: Path) -> List[Dict[str, Any]]:
    """Loads CSV/JSON/XLSX without modifying the original file."""
    if not file_path.exists():
        raise FileNotFoundError(f"Input dataset not found at {file_path}")
    
    suffix = file_path.suffix.lower()
    if suffix == ".csv":
        raw = file_path.read_text(encoding="utf-8-sig")
        reader = list(csv.DictReader(io.StringIO(raw)))
        return reader
    elif suffix == ".json":
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        elif isinstance(data, dict) and "companies" in data:
            return data["companies"]
        raise ValueError("Unsupported JSON structure")
    else:
        raise ValueError(f"Unsupported file format: {suffix}")

def inspect_dataset(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Generates comprehensive data quality report metrics."""
    if not records:
        return {"total_records": 0, "columns": [], "missing_values": {}}
    
    columns = list(records[0].keys())
    total = len(records)
    missing: Dict[str, int] = {c: 0 for c in columns}
    
    for r in records:
        for c in columns:
            val = str(r.get(c, "") or "").strip().lower()
            if not val or val in ("none", "nan", "null", "undisclosed", "-", "unknown"):
                missing[c] += 1
                
    missing_pct = {c: round((cnt / total) * 100, 2) for c, cnt in missing.items()}
    
    return {
        "total_records": total,
        "columns": columns,
        "missing_counts": missing,
        "missing_percentages": missing_pct,
    }
