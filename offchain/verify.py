"""Verify an off-chain report against the hash recorded on the blockchain.

Anyone can run this, typically the Compliance Officer during a compliance audit (DG.5).

Usage:
  python offchain/verify.py --assessment-id 0
  python offchain/verify.py --assessment-id 0 --report reports/customers_v1_assessment_TAMPERED.json
"""
import argparse

from chain_client import ROOT, ChainClient
from hashing import file_hash


def main() -> None:
    p = argparse.ArgumentParser(description="Verify a DQ report against the blockchain")
    p.add_argument("--assessment-id", type=int, required=True)
    p.add_argument("--report", default=str(ROOT / "reports/customers_v1_assessment.json"))
    args = p.parse_args()

    c = ChainClient()
    recomputed = file_hash(args.report)
    match = c.contract.functions.verifyReport(args.assessment_id, recomputed).call(
        {"from": c.accounts["compliance"]})
    assessment = c.contract.functions.assessments(args.assessment_id).call()

    print(f"Report file:        {args.report}")
    print(f"Recomputed SHA-256: {recomputed}")
    print(f"On-chain SHA-256:   0x{assessment[1].hex().removeprefix('0x')}")
    print(f"Approved on-chain:  {assessment[8]}")
    print("Result:             " + ("MATCH - the report has not been modified"
                                    if match else "MISMATCH - the report was modified after it was recorded"))


if __name__ == "__main__":
    main()
