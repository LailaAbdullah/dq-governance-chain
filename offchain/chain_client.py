"""Connection to the DQGovernance smart contract on the local Hardhat network.

Reads the contract ABI from the Hardhat build output and the contract address
from the Ignition deployment, and maps the local test accounts to NDMO roles
(the same mapping the deployment module uses when it grants the roles).
"""
import json
import time
from pathlib import Path

from web3 import Web3
import re

from web3.exceptions import ContractCustomError, ContractLogicError
from web3.logs import DISCARD

ROOT = Path(__file__).resolve().parent.parent
ARTIFACT = ROOT / "blockchain/artifacts/contracts/DQGovernance.sol/DQGovernance.json"
DEPLOYMENT = ROOT / "blockchain/ignition/deployments/chain-31337/deployed_addresses.json"
RPC_URL = "http://127.0.0.1:8545"

# Local Hardhat test accounts -> NDMO roles (see ignition/modules/DQGovernance.ts)
ACCOUNT_INDEX = {"admin": 0, "executive": 1, "analyst": 2, "steward": 3, "compliance": 4}
ROLE_LABEL = {
    "admin": "Admin (role setup only)",
    "executive": "Business Data Executive",
    "analyst": "Data Quality Analyst",
    "steward": "Business Data Steward",
    "compliance": "Compliance Officer",
}


class ChainClient:
    def __init__(self, rpc_url: str = RPC_URL):
        self.w3 = Web3(Web3.HTTPProvider(rpc_url))
        if not self.w3.is_connected():
            raise SystemExit(
                "Cannot reach the local blockchain at " + rpc_url +
                ".\nStart it first in another terminal:  cd blockchain && npx hardhat node")
        if not ARTIFACT.exists():
            raise SystemExit("Contract not compiled. Run:  cd blockchain && npx hardhat compile")
        if not DEPLOYMENT.exists():
            raise SystemExit("Contract not deployed. Run:  cd blockchain && npx hardhat ignition "
                             "deploy ignition/modules/DQGovernance.ts --network localhost")
        abi = json.loads(ARTIFACT.read_text())["abi"]
        address = json.loads(DEPLOYMENT.read_text())["DQGovernanceModule#DQGovernance"]
        if self.w3.eth.get_code(address) in (b"", b"\x00"):
            raise SystemExit("No contract at the deployed address. The node was probably restarted.\n"
                             "Redeploy:  cd blockchain && npx hardhat ignition deploy "
                             "ignition/modules/DQGovernance.ts --network localhost --reset")
        self.contract = self.w3.eth.contract(address=address, abi=abi)
        accounts = self.w3.eth.accounts
        self.accounts = {role: accounts[i] for role, i in ACCOUNT_INDEX.items()}
        self.role_of = {addr: role for role, addr in self.accounts.items()}
        self.ROLE = {
            "executive": self.contract.functions.EXECUTIVE_ROLE().call(),
            "steward": self.contract.functions.STEWARD_ROLE().call(),
        }
        self.tx_log = []  # one entry per transaction: function, role, gas, latency

    # ------------------------------------------------------------------
    def send(self, role: str, fn_name: str, *args):
        """Send a transaction as the account holding `role`. Returns the receipt."""
        fn = getattr(self.contract.functions, fn_name)(*args)
        start = time.perf_counter()
        tx_hash = fn.transact({"from": self.accounts[role]})
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash)
        latency_ms = (time.perf_counter() - start) * 1000
        self.tx_log.append({"function": fn_name, "role": role, "gas_used": receipt.gasUsed,
                            "latency_ms": round(latency_ms, 2), "block": receipt.blockNumber})
        return receipt

    def try_send(self, role: str, fn_name: str, *args) -> str | None:
        """Send a transaction that is expected to be rejected. Returns the reason, or None if it passed."""
        try:
            self.send(role, fn_name, *args)
            return None
        except ContractCustomError as e:
            name = self._custom_error_name(e)
            return f"{name} (account does not hold the required role)" if name == "AccessControlUnauthorizedAccount" else name
        except ContractLogicError as e:
            found = re.search(r"reason string '([^']*)'", str(e))
            return f"'{found.group(1)}'" if found else str(e).replace("execution reverted: ", "")

    def _custom_error_name(self, e: ContractCustomError) -> str:
        data = str(e.data if hasattr(e, "data") else e)
        for item in self.contract.abi:
            if item.get("type") == "error":
                sig = f"{item['name']}({','.join(i['type'] for i in item['inputs'])})"
                if Web3.keccak(text=sig).hex().removeprefix("0x")[:8] in data:
                    return item["name"]
        return "custom error " + data[:10]

    def events(self, name: str, receipt):
        return getattr(self.contract.events, name)().process_receipt(receipt, errors=DISCARD)

    def audit_trail(self) -> list[dict]:
        """All governance events from the contract, in chain order."""
        names = ["DatasetRegistered", "AssessmentSubmitted", "IssueRaised", "IssueResolved",
                 "AssessmentApproved", "AssessmentFinalized"]
        rows = []
        for name in names:
            for ev in getattr(self.contract.events, name)().get_logs(from_block=0):
                actor = next((v for k, v in ev.args.items()
                              if k in ("executive", "assessor", "raisedBy", "resolvedBy", "approver")), None)
                block = self.w3.eth.get_block(ev.blockNumber)
                rows.append({"block": ev.blockNumber, "log_index": ev.logIndex, "time": block.timestamp,
                             "event": name,
                             "actor": ROLE_LABEL.get(self.role_of.get(actor, ""), actor or "Contract (both approvals recorded)")})
        return sorted(rows, key=lambda r: (r["block"], r["log_index"]))
