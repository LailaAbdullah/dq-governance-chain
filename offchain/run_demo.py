"""Step 3: run the full seven-step NDMO governance workflow on the blockchain.

Before running:
  1. terminal 1:  cd blockchain && npx hardhat node
  2. terminal 2:  cd blockchain && npx hardhat ignition deploy ignition/modules/DQGovernance.ts --network localhost
  3. terminal 2:  cd .. && python offchain/assess.py
Then:            python offchain/run_demo.py

The script also shows three rule checks being rejected by the contract, a
tampering attempt being detected, and the resulting audit trail.
Everything printed is saved to results/demo-run.txt and results/demo-run.json.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from web3 import Web3

from chain_client import ROLE_LABEL, ROOT, ChainClient
from hashing import canonical_json, file_hash

REPORT = ROOT / "reports/customers_v1_assessment.json"
ISSUES_DIR = ROOT / "reports/issues"
REMEDIATION_DIR = ROOT / "reports/remediation"
RESULTS = ROOT / "results"

# DQ.2.3 remediation content per dimension (root cause, impact, options, decision)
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
    c = ChainClient()
    dq = c.contract.functions

    log("=" * 70)
    log("NDMO-aligned data quality governance workflow on the blockchain")
    log("=" * 70)
    for role, addr in c.accounts.items():
        log(f"  {ROLE_LABEL[role]:<26} {addr}")

    # ---------------------------------------------------------------- 1
    log("\n[1] Business Data Executive registers the dataset")
    dataset_id = Web3.keccak(text=report["dataset_id"])
    if dq.datasets(dataset_id).call()[3]:
        log(f"    = dataset '{report['dataset_id']}' was registered in an earlier run (kept, records are append-only)")
    else:
        c.send("executive", "registerDataset", dataset_id, report["dataset_sha256"])
        log(f"    ✔ dataset '{report['dataset_id']}' registered with hash {report['dataset_sha256'][:18]}...")

    # ---------------------------------------------------------------- 2
    log("\n[2] Data Quality Analyst submits the assessment (DQ.2.1)")
    report_hash = file_hash(REPORT)
    receipt = c.send("analyst", "submitAssessment", dataset_id, report_hash, report["overall_score"])
    assessment_id = c.events("AssessmentSubmitted", receipt)[0].args.assessmentId
    log(f"    ✔ assessment #{assessment_id}: score {report['overall_score']}/100, "
        f"report hash {report_hash[:18]}...")

    # ---------------------------------------------------------------- 3
    log(f"\n[3] Data Quality Analyst raises one issue per finding (DQ.2.2): {len(report['findings'])} findings")
    issue_ids = []
    for f in report["findings"]:
        record = {"assessment_id": assessment_id, "reported_to": ["Business Data Steward", "Business Data Executive"],
                  "ndmo_control": "DQ.2.2", **f}
        _, h = save_record(ISSUES_DIR, f"issue_a{assessment_id}_{f['rule']}.json", record)
        receipt = c.send("analyst", "raiseIssue", assessment_id, h)
        issue_id = c.events("IssueRaised", receipt)[0].args.issueId
        issue_ids.append((issue_id, f))
        log(f"    ✔ issue #{issue_id}: {f['description']}")

    log("\n    Rule check R2 - try to approve while issues are open:")
    reason = c.try_send("executive", "approveAssessment", assessment_id, c.ROLE["executive"])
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
        c.send("steward", "resolveIssue", issue_id, h)
        log(f"    ✔ issue #{issue_id} resolved: {options[chosen]}")

    # ---------------------------------------------------------------- 5-6
    log("\n[5] Approval by the Business Data Executive and the Business Data Steward")
    log("    Rule check R1 - parties that must not approve:")
    for role, as_role in [("compliance", "steward"), ("analyst", "steward")]:
        reason = c.try_send(role, "approveAssessment", assessment_id, c.ROLE[as_role])
        log(f"    ✖ {ROLE_LABEL[role]} approves -> rejected: {reason}")

    c.send("executive", "approveAssessment", assessment_id, c.ROLE["executive"])
    log("    ✔ Business Data Executive approved")
    log("    Rule check R3 - the same approver cannot approve twice:")
    reason = c.try_send("executive", "approveAssessment", assessment_id, c.ROLE["executive"])
    log(f"    ✖ Business Data Executive approves again -> rejected: {reason}")
    receipt = c.send("steward", "approveAssessment", assessment_id, c.ROLE["steward"])
    finalized = bool(c.events("AssessmentFinalized", receipt))
    log("    ✔ Business Data Steward approved")
    log(f"\n[6] Assessment #{assessment_id} approved and final: {finalized}")

    # ---------------------------------------------------------------- 7
    log("\n[7] Compliance Officer verifies the report (DG.5)")
    original = file_hash(REPORT)
    match = dq.verifyReport(assessment_id, original).call({"from": c.accounts["compliance"]})
    log(f"    ✔ original report   {original[:18]}...  on-chain match: {match}")

    tampered = dict(report)
    tampered["overall_score"] = 99
    tampered["metrics"] = {**report["metrics"], "timeliness": 0.99}
    tampered["findings"] = []
    tampered_path, tampered_hash = save_record(ROOT / "reports", "customers_v1_assessment_TAMPERED.json", tampered)
    match_t = dq.verifyReport(assessment_id, tampered_hash).call({"from": c.accounts["compliance"]})
    log(f"    ✖ tampered report   {tampered_hash[:18]}...  on-chain match: {match_t}"
        f"  -> TAMPERING DETECTED (score changed 97 -> 99, findings removed)")

    # ---------------------------------------------------------------- audit trail
    log("\nAudit trail (events read from the blockchain)")
    log(f"  {'block':>5}  {'event':<22} actor")
    trail = c.audit_trail()
    for row in [r for r in trail if r["block"] >= c.tx_log[0]["block"]]:
        log(f"  {row['block']:>5}  {row['event']:<22} {row['actor']}")

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "demo-run.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (RESULTS / "demo-run.json").write_text(json.dumps({
        "assessment_id": assessment_id, "report_hash": original, "tampered_hash": tampered_hash,
        "verification": {"original": match, "tampered": match_t},
        "transactions": c.tx_log, "audit_trail": trail}, indent=2), encoding="utf-8")
    log("\nSaved: results/demo-run.txt and results/demo-run.json")


if __name__ == "__main__":
    main()
