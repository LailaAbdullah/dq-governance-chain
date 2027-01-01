"""Shared helpers for the Part 5 experiments.

FreshChain   deploys a new DQGovernance contract for each experiment, so every
             scenario starts from a clean state (ids from 0). Only the local
             node is needed:  cd blockchain && npx hardhat node
Workflows    the standard governance workflow on both systems, without printing
Snapshots    every governance record of a system, to count what an attack changed
"""
import json
import sys
from pathlib import Path

EXP = Path(__file__).resolve().parent
ROOT = EXP.parent
sys.path.insert(0, str(ROOT / "offchain"))
sys.path.insert(0, str(ROOT / "baseline"))

from web3 import Web3  # noqa: E402

from chain_client import ACCOUNT_INDEX, ARTIFACT, RPC_URL, ChainClient  # noqa: E402
from hashing import canonical_json, file_hash, text_hash  # noqa: E402

REPORT = ROOT / "reports/customers_v1_assessment.json"
RESULTS = ROOT / "results"
EXP_REPORTS = ROOT / "reports/experiments"


def load_report() -> dict:
    if not REPORT.exists():
        raise SystemExit("No report found. Run first:  python offchain/assess.py")
    return json.loads(REPORT.read_text(encoding="utf-8"))


def tampered_report(report: dict) -> tuple[Path, str]:
    """The forged report an insider wants accepted: score 97 -> 99, findings removed."""
    forged = dict(report)
    forged["overall_score"] = 99
    forged["metrics"] = {**report["metrics"], "timeliness": 0.99}
    forged["findings"] = []
    EXP_REPORTS.mkdir(parents=True, exist_ok=True)
    path = EXP_REPORTS / "customers_v1_assessment_TAMPERED.json"
    path.write_text(canonical_json(forged), encoding="utf-8")
    return path, file_hash(path)


# ---------------------------------------------------------------------- blockchain
class FreshChain(ChainClient):
    """A newly deployed DQGovernance contract with the four NDMO roles granted."""

    def __init__(self, rpc_url: str = RPC_URL):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url))
        if not self.w3.is_connected():
            raise SystemExit("Cannot reach the local blockchain at " + rpc_url +
                             ".\nStart it first in another terminal:  cd blockchain && npx hardhat node")
        if not ARTIFACT.exists():
            raise SystemExit("Contract not compiled. Run:  cd blockchain && npx hardhat compile")
        artifact = json.loads(ARTIFACT.read_text())
        accounts = self.w3.eth.accounts
        self.accounts = {role: accounts[i] for role, i in ACCOUNT_INDEX.items()}
        self.role_of = {addr: role for role, addr in self.accounts.items()}
        self.tx_log = []

        factory = self.w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
        receipt = self.w3.eth.wait_for_transaction_receipt(
            factory.constructor().transact({"from": self.accounts["admin"]}))
        self.deploy_gas = receipt.gasUsed
        self.contract = self.w3.eth.contract(address=receipt.contractAddress, abi=artifact["abi"])
        f = self.contract.functions
        self.ROLE = {"executive": f.EXECUTIVE_ROLE().call(), "analyst": f.ANALYST_ROLE().call(),
                     "steward": f.STEWARD_ROLE().call(), "compliance": f.COMPLIANCE_ROLE().call()}
        self.role_name = {v: k for k, v in self.ROLE.items()}
        for role in ("executive", "analyst", "steward", "compliance"):
            self.send("admin", "grantRole", self.ROLE[role], self.accounts[role])
        self.setup_block = self.w3.eth.block_number   # roles as assigned at setup
        self.tx_log = []

    def logs(self, event: str) -> list:
        return list(getattr(self.contract.events, event)().get_logs(from_block=0))


def chain_workflow(c: FreshChain, dataset: str, data_hash: str, report_hash: str, score: int,
                   n_issues: int, resolve: bool = True, approvers=("executive", "steward")) -> tuple[int, list]:
    ds = Web3.keccak(text=dataset)
    if not c.contract.functions.datasets(ds).call()[3]:
        c.send("executive", "registerDataset", ds, data_hash)
    receipt = c.send("analyst", "submitAssessment", ds, report_hash, score)
    aid = c.events("AssessmentSubmitted", receipt)[0].args.assessmentId
    issues = []
    for k in range(n_issues):
        receipt = c.send("analyst", "raiseIssue", aid, text_hash(f"{dataset}/a{aid}/issue{k}"))
        issues.append(c.events("IssueRaised", receipt)[0].args.issueId)
    if resolve:
        for iid in issues:
            c.send("steward", "resolveIssue", iid, text_hash(f"remediation/issue{iid}"))
    for role in approvers:
        c.send(role, "approveAssessment", aid, c.ROLE[role])
    return aid, issues


def chain_snapshot(c: FreshChain) -> dict:
    """Every governance record held in contract storage."""
    f = c.contract.functions
    snap = {}
    for ev in c.logs("DatasetRegistered"):
        snap["dataset/" + ev.args.datasetId.hex()] = list(f.datasets(ev.args.datasetId).call())
    for i in range(f.assessmentCount().call()):
        snap[f"assessment/{i}"] = list(f.assessments(i).call())
    for i in range(f.issueCount().call()):
        snap[f"issue/{i}"] = list(f.issues(i).call())
    return snap


# ---------------------------------------------------------------------- baseline
def baseline_workflow(db, dataset: str, data_hash: str, report_hash: str, score: int,
                      n_issues: int, resolve: bool = True, approvers=("executive", "steward")) -> tuple[int, list]:
    from db_client import ROLE as DB_ROLE
    if not db.query("SELECT 1 FROM dq.datasets WHERE dataset_id = %s", (dataset,)):
        db.call("executive", "register_dataset", dataset, data_hash)
    aid = db.call("analyst", "submit_assessment", dataset, report_hash, score)
    issues = [db.call("analyst", "raise_issue", aid, text_hash(f"{dataset}/a{aid}/issue{k}"))
              for k in range(n_issues)]
    if resolve:
        for iid in issues:
            db.call("steward", "resolve_issue", iid, text_hash(f"remediation/issue{iid}"))
    for role in approvers:
        db.call(role, "approve_assessment", aid, DB_ROLE[role])
    return aid, issues


BASELINE_TABLES = {  # table -> key columns
    "datasets": ["dataset_id"], "assessments": ["assessment_id"], "issues": ["issue_id"],
    "issue_resolutions": ["issue_id"], "approvals": ["assessment_id", "role"],
}


def baseline_snapshot(db) -> dict:
    snap = {}
    for table, keys in BASELINE_TABLES.items():
        for (row,) in db.query(f"SELECT to_jsonb(t) FROM dq.{table} t"):
            snap[table + "/" + "/".join(str(row[k]) for k in keys)] = row
    return snap


def compare(before: dict, after: dict) -> dict:
    """How many of the original records are still present and unchanged."""
    unchanged = sum(1 for k, v in before.items() if after.get(k) == v)
    return {"original_records": len(before), "unchanged": unchanged,
            "changed_or_removed": len(before) - unchanged,
            "added": len(set(after) - set(before)),
            "unchanged_pct": round(100 * unchanged / len(before), 1) if before else 100.0}
