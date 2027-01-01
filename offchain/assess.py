"""Step 2 (off-chain): Data Quality Analyst assesses a dataset.

Measures the six data quality dimensions defined in NDMO control DQ.2.1:
completeness, uniqueness, timeliness, validity, accuracy and consistency.
Each measurement is a documented Data Quality Rule (DQ.2.1 asks for the rule
owner, description, dimension, attributes, metric and escalation threshold).

Output:
  reports/<dataset_id>_assessment.json  the full report (stays off-chain)
  printed: the dataset SHA-256 and the report SHA-256 (these go on-chain)

Usage:
  python offchain/assess.py
  python offchain/assess.py --dataset data/customers_v1.csv --dataset-id customers_v1
"""
import argparse
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from hashing import canonical_json, file_hash, report_hash

ROOT = Path(__file__).resolve().parent.parent
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE_RE = re.compile(r"^05\d{8}$")  # Saudi mobile format
REQUIRED = ["customer_id", "name", "email", "phone", "age", "city", "registration_date", "last_updated"]

# Data Quality Rules (NDMO DQ.2.1). Threshold = escalation threshold:
# a metric below it becomes a finding, and each finding is raised as an issue on-chain.
RULES = [
    {"id": "DQR-01", "dimension": "completeness", "attributes": REQUIRED, "threshold": 0.98,
     "description": "All required fields of a customer record are populated.",
     "metric": "populated required cells / total required cells"},
    {"id": "DQR-02", "dimension": "uniqueness", "attributes": ["customer_id"], "threshold": 1.00,
     "description": "Each customer appears only once.",
     "metric": "distinct customer_id / total records"},
    {"id": "DQR-03", "dimension": "timeliness", "attributes": ["last_updated"], "threshold": 0.95,
     "description": "Records were updated within the last 12 months.",
     "metric": "records updated within 365 days of the reference date / records with a date"},
    {"id": "DQR-04", "dimension": "validity", "attributes": ["email", "phone", "age"], "threshold": 0.98,
     "description": "Values conform to format, type and range (email format, 05XXXXXXXX phone, age 18-100).",
     "metric": "values passing format/type/range checks / populated values checked"},
    {"id": "DQR-05", "dimension": "accuracy", "attributes": ["age", "city"], "threshold": 0.98,
     "description": "Values match the trusted reference source.",
     "metric": "values equal to the reference / values compared"},
    {"id": "DQR-06", "dimension": "consistency", "attributes": ["email", "phone"], "threshold": 0.98,
     "description": "Values are consistent with the billing system (second source).",
     "metric": "values equal in both sources / values compared"},
]


def ratio(good: int, total: int) -> float:
    return round(good / total, 4) if total else 1.0


def measure(df: pd.DataFrame, reference: pd.DataFrame, billing: pd.DataFrame, ref_date: date) -> dict:
    results = {}

    # Completeness
    cells = df[REQUIRED]
    populated = int(cells.notna().sum().sum())
    results["completeness"] = (populated, cells.size)

    # Uniqueness
    results["uniqueness"] = (int(df["customer_id"].nunique()), len(df))

    # Timeliness
    updated = pd.to_datetime(df["last_updated"], errors="coerce").dropna()
    cutoff = pd.Timestamp(ref_date - timedelta(days=365))
    results["timeliness"] = (int((updated >= cutoff).sum()), len(updated))

    # Validity: one check per populated value
    good = total = 0
    for v in df["email"].dropna():
        total += 1; good += bool(EMAIL_RE.match(str(v)))
    for v in df["phone"].dropna():
        total += 1; good += bool(PHONE_RE.match(str(v)))
    for v in df["age"].dropna():
        total += 1
        try:
            good += 18 <= int(float(v)) <= 100
        except ValueError:
            pass
    results["validity"] = (good, total)

    # Accuracy: compare with the trusted clean reference (first occurrence of each customer)
    first = df.drop_duplicates("customer_id").set_index("customer_id")
    ref = reference.set_index("customer_id")
    good = total = 0
    for col in ["age", "city"]:
        both = first[[col]].join(ref[[col]], rsuffix="_ref", how="inner").dropna()
        total += len(both)
        good += int((both[col].astype(str).str.replace(r"\.0$", "", regex=True)
                     == both[f"{col}_ref"].astype(str)).sum())
    results["accuracy"] = (good, total)

    # Consistency: compare with the billing system
    bill = billing.set_index("customer_id")
    good = total = 0
    for col in ["email", "phone"]:
        both = first[[col]].join(bill[[col]], rsuffix="_billing", how="inner").dropna()
        total += len(both)
        good += int((both[col].astype(str) == both[f"{col}_billing"].astype(str)).sum())
    results["consistency"] = (good, total)

    return results


def build_report(args) -> dict:
    df = pd.read_csv(args.dataset, dtype={"phone": str})
    reference = pd.read_csv(args.reference, dtype={"phone": str})
    billing = pd.read_csv(args.billing, dtype={"phone": str})
    ref_date = date.fromisoformat(args.reference_date)

    raw = measure(df, reference, billing, ref_date)
    metrics, details, findings = {}, {}, []
    for rule in RULES:
        dim = rule["dimension"]
        good, total = raw[dim]
        value = ratio(good, total)
        metrics[dim] = value
        details[dim] = {"rule": rule["id"], "passed": good, "checked": total, "failed": total - good}
        if value < rule["threshold"]:
            findings.append({
                "rule": rule["id"], "dimension": dim, "metric": value,
                "threshold": rule["threshold"], "failed_records": total - good,
                "description": f"{dim} {value:.2%} is below the threshold {rule['threshold']:.0%}",
            })

    return {
        "report_version": 1,
        "standard": "NDMO Data Management and Personal Data Protection Standards v1.5, control DQ.2.1",
        "dataset_id": args.dataset_id,
        "dataset_file": Path(args.dataset).name,
        "dataset_sha256": file_hash(args.dataset),
        "records": len(df),
        "reference_date": ref_date.isoformat(),
        "sources": {"reference": Path(args.reference).name, "secondary": Path(args.billing).name},
        "assessed_by": args.analyst,
        "assessed_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "rules": [{**r, "owner": "Data Quality Analyst"} for r in RULES],
        "metrics": metrics,
        "details": details,
        "overall_score": round(sum(metrics.values()) / len(metrics) * 100),
        "findings": findings,
    }


def main() -> None:
    p = argparse.ArgumentParser(description="Six-dimension NDMO data quality assessment")
    p.add_argument("--dataset", default=str(ROOT / "data/customers_v1.csv"))
    p.add_argument("--dataset-id", default="customers_v1")
    p.add_argument("--reference", default=str(ROOT / "data/customers_clean.csv"))
    p.add_argument("--billing", default=str(ROOT / "data/customers_billing.csv"))
    p.add_argument("--reference-date", default="2026-12-01")
    p.add_argument("--analyst", default="analyst-01")
    p.add_argument("--out-dir", default=str(ROOT / "reports"))
    args = p.parse_args()

    report = build_report(args)
    out_dir = Path(args.out_dir); out_dir.mkdir(exist_ok=True)
    out = out_dir / f"{args.dataset_id}_assessment.json"
    # Saved in canonical form, so anyone re-hashing the file content gets the same hash
    out.write_text(canonical_json(report), encoding="utf-8")

    print(f"Dataset: {report['dataset_file']} ({report['records']} records)")
    print(f"{'Dimension':<14}{'Score':>9}{'Threshold':>11}  Status")
    for rule in RULES:
        dim = rule["dimension"]
        status = "OK" if report["metrics"][dim] >= rule["threshold"] else "FINDING"
        print(f"{dim:<14}{report['metrics'][dim]:>9.2%}{rule['threshold']:>11.0%}  {status}")
    print(f"Overall score: {report['overall_score']}/100  |  findings: {len(report['findings'])}")
    print(f"Report saved:   {out}")
    print(f"dataset_sha256: {report['dataset_sha256']}")
    print(f"report_sha256:  {report_hash(report)}")


if __name__ == "__main__":
    main()
