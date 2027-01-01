# DQGovernance smart contract

Part 1 of the proof of concept for *A Blockchain-Based Framework for Tamper-Evident
Data Quality Governance in Multi-Stakeholder Environments* (NDMO-aligned).

## What the contract does

| Step | Function | Who (NDMO role) | Rule enforced |
| --- | --- | --- | --- |
| 1 | `registerDataset(datasetId, dataHash)` | Business Data Executive | - |
| 2 | `submitAssessment(datasetId, reportHash, score)` | Data Quality Analyst (DQ.2.1) | - |
| 3 | `raiseIssue(assessmentId, descriptionHash)` | Data Quality Analyst (DQ.2.2) | - |
| 4 | `resolveIssue(issueId, remediationHash)` | Business Data Steward (DQ.2.3) | - |
| 5-6 | `approveAssessment(assessmentId, role)` | Business Data Executive **and** Business Data Steward | R1, R2, R3 |
| 7 | `verifyReport(assessmentId, reportHash)` | Anyone, e.g. Compliance Officer (DG.5) | - |

- **R1** The assessor cannot approve their own assessment; the Compliance Officer cannot approve at all.
- **R2** An assessment with open issues cannot be approved.
- **R3** Approval needs both the Executive and the Steward, from two distinct accounts.
- **R4** No function updates or deletes a record (append-only). A correction is a new assessment.

Every action emits an event; together the events form the audit trail.

## Requirements

- Node.js 22 or later
- Internet access the first time you compile (Hardhat downloads solc 0.8.28)

## Commands

```bash
npm install            # install dependencies
npx hardhat compile    # compile the contract
npx hardhat test       # run the 14 tests
npx hardhat test --gas-stats   # tests + gas usage per function

# local network + deployment (two terminals)
npx hardhat node
npx hardhat ignition deploy ignition/modules/DQGovernance.ts --network localhost
```

The deployment grants the roles to local test accounts:
account 1 = Business Data Executive, 2 = Data Quality Analyst,
3 = Business Data Steward, 4 = Compliance Officer (account 0 is the admin).

The contract address is written to
`ignition/deployments/chain-31337/deployed_addresses.json`.

`results/test-and-gas-results.txt` holds the test output and gas table from our run.
