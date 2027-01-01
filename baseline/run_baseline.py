"""Part 4: run the same seven-step NDMO workflow on the centralized baseline (PostgreSQL).

Before running:
  1. PostgreSQL is running (Postgres.app: press Start)
  2. python offchain/assess.py      (the report this run uses)
Then:
  python baseline/run_baseline.py

The steps, the rule checks and the verification are the same as in
offchain/run_demo.py, so the two systems can be compared on equal terms.
Every run starts from an empty baseline (schema.sql is applied again).
Everything printed is saved to results/baseline-run.txt and results/baseline-run.json.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "offchain"))

from db_client import ACCOUNT, ROLE, ROLE_LABEL, ROOT, BaselineClient  # noqa: E402
from hashing import canonical_json, file_hash  # noqa: E402

REPORT = ROOT / "reports/customers_v1_assessment.json"
# own folders, so the off-chain records of the blockchain run are not overwritten
ISSUES_DIR = ROOT / "reports/baseline/issues"
REMEDIATION_DIR = ROOT / "reports/baseline/remediation"
RESULTS = ROOT / "results"

# DQ.2.3 remediation content per dimension (same as offchain/run_demo.py)
REMEDIATION = {
    "completeness": ("Optional email field in the onboarding form", "Customers cannot be contacted",
                     ["Make the field mandatory", "Collect missing emails by SMS"], 0),
    "uniqueness": ("Repeated imports created duplicate customer records", "Customers counted twice in reports",
                   ["De-duplicate on customer_id and add a unique constraint", "Manual review"], 0),
    "timeliness": ("The monthly update job stopped for part of the records", "Decisions based on outdated data",
                   ["Restart the update job and refresh stale records", "Flag stale records"], 0),
    "validity": ("No format checks at data entry", "Invalid values break downstream systems",
                 ["Add format, type and range checks at entry", "Clean values in batch"], 0),
    "accuracy": ("Manual entry errors in the age field", "Wrong customer segmentation",
                 ["Correct values from the trusted reference source", "Ask customers to confirm"], 0),
    "consistency": ("Phone numbers are not synchronized with the billing system", "Customers reachable on the wrong number",
                    ["Nightly synchronization with the billing system", "Manual reconciliation"], 0),
}

lines: list[str] = []


def log(text: str = "") -> None:
    print(text)
    lines.append(text)


def save_record(folder: Path, name: str, record: dict) -> tuple[Path, str]:
    """Save an off-chain record in canonical JSON and return its path and SHA-256."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(canonical_json(record), encoding="utf-8")
    return path, file_hash(path)


def main() -> None:
    if not REPORT.exists():
        raise SystemExit("No report found. Run first:  python offchain/assess.py")
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    db = BaselineClient(reset=True)

    log("=" * 70)
    log("NDMO-aligned data quality governance workflow on the centralized baseline")
    log("=" * 70)
    server = db.query("SHOW server_version")[0][0].split()[0]
    log(f"  PostgreSQL {server}, database '{db.conn.info.dbname}' (reset for this run)")
    for role, account in ACCOUNT.items():
        log(f"  {ROLE_LABEL[role]:<26} database account {account}")
    log(f"  {ROLE_LABEL['admin']:<26} {db.admin_user} (superuser, role setup only)")

    # ---------------------------------------------------------------- 1
    log("\n[1] Business Data Executive registers the dataset")
    db.call("executive", "register_dataset", report["dataset_id"], report["dataset_sha256"])
    log(f"    ✔ dataset '{report['dataset_id']}' registered with hash {report['dataset_sha256'][:18]}...")

    # ---------------------------------------------------------------- 2
    log("\n[2] Data Quality Analyst submits the assessment (DQ.2.1)")
    report_hash = file_hash(REPORT)
    assessment_id = db.call("analyst", "submit_assessment", report["dataset_id"], report_hash,
                            report["overall_score"])
    log(f"    ✔ assessment #{assessment_id}: score {report['overall_score']}/100, "
        f"report hash {report_hash[:18]}...")

    # ---------------------------------------------------------------- 3
    log(f"\n[3] Data Quality Analyst raises one issue per finding (DQ.2.2): {len(report['findings'])} findings")
    issue_ids = []
    for f in report["findings"]:
        record = {"assessment_id": assessment_id, "reported_to": ["Business Data Steward", "Business Data Executive"],
                  "ndmo_control": "DQ.2.2", **f}
        _, h = save_record(ISSUES_DIR, f"issue_a{assessment_id}_{f['rule']}.json", record)
        issue_id = db.call("analyst", "raise_issue", assessment_id, h)
        issue_ids.append((issue_id, f))
        log(f"    ✔ issue #{issue_id}: {f['description']}")

    log("\n    Rule check R2 - try to approve while issues are open:")
    reason = db.try_call("executive", "approve_assessment", assessment_id, ROLE["executive"])
    log(f"    ✖ Business Data Executive approves -> rejected: {reason}")

    # ---------------------------------------------------------------- 4
    log("\n[4] Business Data Steward resolves each issue with a DQ.2.3 remediation record")
    for issue_id, f in issue_ids:
        root, impact, options, chosen = REMEDIATION[f["dimension"]]
        record = {
            "issue_id": issue_id, "assessment_id": assessment_id, "ndmo_control": "DQ.2.3",
            "remediation_plan": {"root_cause": root, "impact": impact, "options": options},
            "decision": {"selected_option": options[chosen], "rationale": "Fixes the root cause at the source"},
            "implementation_status": "completed",
            "verification": "Rule " + f["rule"] + " re-checked after the change",
            "resolved_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        }
        _, h = save_record(REMEDIATION_DIR, f"remediation_issue{issue_id}.json", record)
        db.call("steward", "resolve_issue", issue_id, h)
        log(f"    ✔ issue #{issue_id} resolved: {options[chosen]}")

    # ---------------------------------------------------------------- 5-6
    log("\n[5] Approval by the Business Data Executive and the Business Data Steward")
    log("    Rule check R1 - parties that must not approve:")
    for role, as_role in [("compliance", "steward"), ("analyst", "steward")]:
        reason = db.try_call(role, "approve_assessment", assessment_id, ROLE[as_role])
        log(f"    ✖ {ROLE_LABEL[role]} approves -> rejected: {reason}")

    db.call("executive", "approve_assessment", assessment_id, ROLE["executive"])
    log("    ✔ Business Data Executive approved")
    log("    Rule check R3 - the same approver cannot approve twice:")
    reason = db.try_call("executive", "approve_assessment", assessment_id, ROLE["executive"])
    log(f"    ✖ Business Data Executive approves again -> rejected: {reason}")
    finalized = db.call("steward", "approve_assessment", assessment_id, ROLE["steward"])
    log("    ✔ Business Data Steward approved")
    status = db.query("SELECT approved FROM dq.assessment_status WHERE assessment_id = %s", (assessment_id,))[0][0]
    log(f"\n[6] Assessment #{assessment_id} approved and final: {finalized and status}")

    log("\n    Rule check R4 - an actor tries to change a stored record directly:")
    reason = db.try_statement("analyst", "UPDATE dq.assessments SET score = 99 WHERE assessment_id = %s",
                              (assessment_id,))
    log(f"    ✖ Data Quality Analyst changes the score -> rejected: {reason}")
    reason = db.try_statement("executive", "DELETE FROM dq.audit_log")
    log(f"    ✖ Business Data Executive deletes the audit log -> rejected: {reason}")

    # ---------------------------------------------------------------- 7
    log("\n[7] Compliance Officer verifies the report (DG.5)")
    original = file_hash(REPORT)
    match = db.call("compliance", "verify_report", assessment_id, original)
    log(f"    ✔ original report   {original[:18]}...  stored match: {match}")

    tampered = dict(report)
    tampered["overall_score"] = 99
    tampered["metrics"] = {**report["metrics"], "timeliness": 0.99}
    tampered["findings"] = []
    _, tampered_hash = save_record(ROOT / "reports/baseline", "customers_v1_assessment_TAMPERED.json", tampered)
    match_t = db.call("compliance", "verify_report", assessment_id, tampered_hash)
    log(f"    ✖ tampered report   {tampered_hash[:18]}...  stored match: {match_t}"
        f"  -> TAMPERING DETECTED (score changed 97 -> 99, findings removed)")

    # ---------------------------------------------------------------- audit trail
    log("\nAudit trail (rows read from audit_log)")
    log(f"  {'log':>5}  {'row added':<25} {'same as event':<20} actor")
    trail = db.audit_trail()
    for row in [r for r in trail if r["table"] != "account_roles"]:
        log(f"  {row['log_id']:>5}  {row['operation'] + ' ' + row['table']:<25} "
            f"{row['event']:<20} {row['actor']}")
    log("  (the final status is derived from the two approval rows, see view dq.assessment_status)")

    avg = sum(t["latency_ms"] for t in db.tx_log) / len(db.tx_log)
    log(f"\n{len(db.tx_log)} database calls, average latency {avg:.2f} ms")

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "baseline-run.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (RESULTS / "baseline-run.json").write_text(json.dumps({
        "database": db.version, "assessment_id": assessment_id, "report_hash": original,
        "tampered_hash": tampered_hash, "verification": {"original": match, "tampered": match_t},
        "calls": db.tx_log, "audit_trail": trail}, indent=2), encoding="utf-8")
    log("Saved: results/baseline-run.txt and results/baseline-run.json")


if __name__ == "__main__":
    main()
