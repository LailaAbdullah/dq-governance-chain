"""Part 5, experiment 2: latency and gas of each governance operation on both systems.

Before running (two things must be running):
  1. the local blockchain:  cd blockchain && npx hardhat node      (no deployment needed)
  2. PostgreSQL (Postgres.app: Running)
Then:
  python experiments/run_benchmark.py            (100 runs; --runs N to change)

Each run is the full workflow of the demo: register the dataset, submit the
assessment, raise and resolve 4 issues, two approvals, and one verification.
The first runs are a warm-up and are not counted. Latency is measured from the
client: for the blockchain, from sending the transaction to receiving its
receipt; for the baseline, from calling the function to receiving its result.
Note: the local Hardhat node mines each transaction at once. A real consortium
network adds its block time (often 1-5 s) to every write.
Results are saved to results/benchmark.txt, .json and .csv.
"""
import argparse
import csv
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lab import REPORT, RESULTS, FreshChain, baseline_workflow, chain_workflow, file_hash, load_report  # noqa: E402

from db_client import BaselineClient  # noqa: E402

OPERATIONS = [  # key, label
    ("register", "Register dataset"),
    ("submit", "Submit assessment"),
    ("raise", "Raise issue"),
    ("resolve", "Resolve issue"),
    ("approve_first", "First approval"),
    ("approve_final", "Final approval"),
    ("verify", "Verify report (read)"),
]
CHAIN_FN = {"registerDataset": "register", "submitAssessment": "submit", "raiseIssue": "raise",
            "resolveIssue": "resolve"}
DB_FN = {"register_dataset": "register", "submit_assessment": "submit", "raise_issue": "raise",
         "resolve_issue": "resolve", "verify_report": "verify"}
WARMUP = 5
N_ISSUES = 4


def label_ops(tx_log: list, fn_map: dict, approve_name: str) -> list[dict]:
    """Name each call after the operation; the two approvals of a run are first and final."""
    out, approvals_seen = [], 0
    for t in tx_log:
        if t["function"] == approve_name:
            op = "approve_first" if approvals_seen % 2 == 0 else "approve_final"
            approvals_seen += 1
        else:
            op = fn_map[t["function"]]
        out.append({**t, "op": op})
    return out


def run_chain(runs: int, report: dict, report_hash: str) -> tuple[list[dict], int]:
    c = FreshChain()
    verify = []
    for i in range(WARMUP + runs):
        if i == WARMUP:
            c.tx_log = []
            verify = []
        aid, _ = chain_workflow(c, f"bench-{i}", report["dataset_sha256"], report_hash,
                                report["overall_score"], N_ISSUES)
        start = time.perf_counter()
        c.contract.functions.verifyReport(aid, report_hash).call({"from": c.accounts["compliance"]})
        verify.append({"function": "verifyReport", "op": "verify", "gas_used": None,
                       "latency_ms": round((time.perf_counter() - start) * 1000, 3)})
        print(f"\r  blockchain run {i + 1}/{WARMUP + runs}", end="", flush=True)
    print()
    return label_ops(c.tx_log, CHAIN_FN, "approveAssessment") + verify, c.deploy_gas


def run_baseline(runs: int, report: dict, report_hash: str) -> list[dict]:
    db = BaselineClient(reset=True)
    for i in range(WARMUP + runs):
        if i == WARMUP:
            db.tx_log = []
        aid, _ = baseline_workflow(db, f"bench-{i}", report["dataset_sha256"], report_hash,
                                   report["overall_score"], N_ISSUES)
        db.call("compliance", "verify_report", aid, report_hash)
        print(f"\r  baseline run {i + 1}/{WARMUP + runs}", end="", flush=True)
    print()
    return label_ops(db.tx_log, DB_FN, "approve_assessment")


def compiler_settings() -> str:
    """Optimizer setting of the build that produced the contract artifact."""
    from chain_client import ARTIFACT
    build_id = json.loads(ARTIFACT.read_text()).get("buildInfoId")
    info = ARTIFACT.parents[2] / "build-info" / f"{build_id}.json"
    try:
        opt = json.loads(info.read_text())["input"]["settings"].get("optimizer") or {}
    except (OSError, KeyError, ValueError):
        return "unknown"
    return f"optimizer on, {opt.get('runs')} runs" if opt.get("enabled") else "optimizer off"


def stats(values: list[float]) -> dict:
    values = sorted(values)
    return {"n": len(values), "mean": statistics.fmean(values), "median": statistics.median(values),
            "p95": values[min(len(values) - 1, round(0.95 * (len(values) - 1)))],
            "stdev": statistics.stdev(values) if len(values) > 1 else 0.0}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=100)
    args = parser.parse_args()
    report = load_report()
    report_hash = file_hash(REPORT)

    print(f"Experiment 2 - performance, {args.runs} runs of the full workflow per system "
          f"(+{WARMUP} warm-up runs)")
    chain_calls, deploy_gas = run_chain(args.runs, report, report_hash)
    db_calls = run_baseline(args.runs, report, report_hash)

    summary = []
    for op, label in OPERATIONS:
        ch = [t for t in chain_calls if t["op"] == op]
        bl = [t for t in db_calls if t["op"] == op]
        gas = [t["gas_used"] for t in ch if t["gas_used"] is not None]
        row = {"op": op, "operation": label,
               "chain_latency_ms": stats([t["latency_ms"] for t in ch]),
               "baseline_latency_ms": stats([t["latency_ms"] for t in bl]),
               "gas": stats(gas) if gas else None}
        summary.append(row)

    def per_run(calls):
        writes = [t["latency_ms"] for t in calls if t["op"] != "verify"]
        per = len(writes) // args.runs
        return stats([sum(writes[i * per:(i + 1) * per]) for i in range(args.runs)])

    workflow = {"chain_ms": per_run(chain_calls), "baseline_ms": per_run(db_calls),
                "chain_gas": sum(r["gas"]["mean"] * (N_ISSUES if r["op"] in ("raise", "resolve") else 1)
                                 for r in summary if r["gas"])}

    lines = [f"Experiment 2 - performance ({args.runs} runs per system, local Hardhat node with instant "
             f"mining, PostgreSQL on the same machine)", ""]
    lines.append(f"{'Operation':<22}{'Blockchain mean':>16}{'p95':>9}{'Baseline mean':>15}{'p95':>9}"
                 f"{'Ratio':>8}{'Gas (mean)':>13}")
    for r in summary:
        ch, bl = r["chain_latency_ms"], r["baseline_latency_ms"]
        gas = f"{r['gas']['mean']:,.0f}" if r["gas"] else "-"
        lines.append(f"{r['operation']:<22}{ch['mean']:>13.2f} ms{ch['p95']:>6.2f} ms"
                     f"{bl['mean']:>12.2f} ms{bl['p95']:>6.2f} ms{ch['mean'] / bl['mean']:>7.0f}x{gas:>13}")
    lines += ["",
              f"Full workflow (12 writes): blockchain {workflow['chain_ms']['mean']:.1f} ms, "
              f"baseline {workflow['baseline_ms']['mean']:.1f} ms, {workflow['chain_gas']:,.0f} gas",
              f"Contract deployment: {deploy_gas:,} gas (once); contract compiled with {compiler_settings()}",
              "Note: with instant mining the blockchain latency is a lower bound; a consortium network",
              "adds its block time (often 1-5 s) to every write. Reads are not transactions and stay fast."]
    print("\n" + "\n".join(lines))

    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "benchmark.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (RESULTS / "benchmark.json").write_text(json.dumps({
        "runs": args.runs, "warmup_runs": WARMUP, "compiler": compiler_settings(), "issues_per_run": N_ISSUES, "deploy_gas": deploy_gas,
        "summary": summary, "workflow": workflow,
        "samples": {"blockchain": chain_calls, "baseline": db_calls}}, indent=2), encoding="utf-8")
    with open(RESULTS / "benchmark.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["operation", "blockchain_mean_ms", "blockchain_median_ms", "blockchain_p95_ms",
                    "baseline_mean_ms", "baseline_median_ms", "baseline_p95_ms", "gas_mean"])
        for r in summary:
            ch, bl = r["chain_latency_ms"], r["baseline_latency_ms"]
            w.writerow([r["operation"], f"{ch['mean']:.3f}", f"{ch['median']:.3f}", f"{ch['p95']:.3f}",
                        f"{bl['mean']:.3f}", f"{bl['median']:.3f}", f"{bl['p95']:.3f}",
                        f"{r['gas']['mean']:.0f}" if r["gas"] else ""])
    print("\nSaved: results/benchmark.txt, results/benchmark.json, results/benchmark.csv")


if __name__ == "__main__":
    main()
