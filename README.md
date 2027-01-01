# dq-governance-chain

Proof of concept for *A Blockchain-Based Framework for Tamper-Evident Data Quality
Governance in Multi-Stakeholder Environments*, aligned with the Saudi NDMO standards.

```
dq-governance-chain/
├── blockchain/   Part 1 - DQGovernance smart contract (Hardhat)
├── offchain/     Part 2 - data generation, six-dimension DQ assessment, hashing
├── data/         datasets (stay off-chain)
├── reports/      DQ assessment reports in JSON (stay off-chain)
└── results/      outputs used in the paper
```

## Part 2 - Data quality assessment (off-chain)

Requires Python 3.10+.

```bash
pip install -r requirements.txt
python offchain/generate_data.py   # builds data/ (fixed seed, same result every time)
python offchain/assess.py          # assesses data/customers_v1.csv, writes reports/
```

`generate_data.py` creates a clean customer dataset (the trusted reference), a
billing-system copy (second source), and `customers_v1.csv` with known errors.
`data/injection_log.json` records exactly which errors were injected.

`assess.py` measures the six NDMO DQ.2.1 dimensions as documented rules
(owner, description, attributes, metric, threshold):

| Rule | Dimension | Check |
| --- | --- | --- |
| DQR-01 | Completeness | required fields populated |
| DQR-02 | Uniqueness | one record per customer_id |
| DQR-03 | Timeliness | updated within 12 months |
| DQR-04 | Validity | email format, 05XXXXXXXX phone, age 18-100 |
| DQR-05 | Accuracy | age and city match the clean reference |
| DQR-06 | Consistency | email and phone match the billing system |

A metric below its threshold becomes a *finding*; each finding is raised as an
issue on-chain in Part 3. The report is saved in canonical JSON, so the SHA-256
of the file equals the report hash that is stored on-chain.
