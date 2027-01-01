"""Step 0: build the test data.

Creates three files in data/:
  customers_clean.csv    the clean "true" data (reference for ACCURACY)
  customers_billing.csv  a second system's copy of email/phone (source for CONSISTENCY)
  customers_v1.csv       the clean data with KNOWN errors injected (the dataset we assess)
  injection_log.json     exactly which errors were injected (ground truth)

Everything uses a fixed random seed, so running it again gives the same files.
"""
import json
import random
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

SEED = 42
N_CUSTOMERS = 2000
REFERENCE_DATE = date(2026, 12, 1)  # "today" for the timeliness rule
DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Share of records that receive each type of error
ERROR_RATES = {
    "missing_email": 0.05,        # completeness
    "duplicate_rows": 0.02,       # uniqueness
    "stale_last_updated": 0.10,   # timeliness
    "invalid_values": 0.04,       # validity (bad email / age / phone format)
    "inaccurate_age": 0.03,       # accuracy (valid-looking but wrong)
    "inconsistent_phone": 0.03,   # consistency (differs from billing system)
}

FIRST = ["Ahmed", "Mohammed", "Fahad", "Abdullah", "Khalid", "Saad", "Omar", "Faisal",
         "Noura", "Sara", "Reem", "Laila", "Amani", "Raneem", "Hessa", "Maha"]
LAST = ["Alotaibi", "Alqahtani", "Alshehri", "Alharbi", "Alghamdi", "Alzahrani",
        "Aldosari", "Almutairi", "Alsehli", "Alrehaili", "Almohaymid", "Alanazi"]
CITIES = ["Riyadh", "Jeddah", "Madinah", "Makkah", "Dammam", "Taif", "Tabuk", "Abha"]


def build_clean(rng: random.Random) -> pd.DataFrame:
    rows = []
    for i in range(1, N_CUSTOMERS + 1):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        registered = REFERENCE_DATE - timedelta(days=rng.randint(400, 2500))
        updated = REFERENCE_DATE - timedelta(days=rng.randint(0, 300))  # all fresh in clean data
        rows.append({
            "customer_id": f"C{i:05d}",
            "name": f"{first} {last}",
            "email": f"{first.lower()}.{last.lower()}{i}@example.com",
            "phone": "05" + "".join(str(rng.randint(0, 9)) for _ in range(8)),
            "age": rng.randint(18, 80),
            "city": rng.choice(CITIES),
            "registration_date": registered.isoformat(),
            "last_updated": updated.isoformat(),
        })
    return pd.DataFrame(rows)


def inject_errors(clean: pd.DataFrame, rng: random.Random) -> tuple[pd.DataFrame, dict]:
    df = clean.copy()
    df["age"] = df["age"].astype(object)
    ids = list(df.index)
    log = {}

    def pick(rate: float) -> list[int]:
        return rng.sample(ids, int(len(ids) * rate))

    rows = pick(ERROR_RATES["missing_email"])
    df.loc[rows, "email"] = None
    log["missing_email"] = len(rows)

    rows = pick(ERROR_RATES["stale_last_updated"])
    for r in rows:
        df.at[r, "last_updated"] = (REFERENCE_DATE - timedelta(days=rng.randint(400, 900))).isoformat()
    log["stale_last_updated"] = len(rows)

    rows = pick(ERROR_RATES["invalid_values"])
    kinds = {"email": 0, "age": 0, "phone": 0}
    for n, r in enumerate(rows):
        kind = ["email", "age", "phone"][n % 3]
        if kind == "email":
            df.at[r, "email"] = f"customer{r}example.com"          # no @
        elif kind == "age":
            df.at[r, "age"] = rng.choice([-5, 0, 150, 230])          # out of range
        else:
            df.at[r, "phone"] = "9" + "".join(str(rng.randint(0, 9)) for _ in range(5))  # bad format
        kinds[kind] += 1
    log["invalid_values"] = kinds

    rows = pick(ERROR_RATES["inaccurate_age"])
    changed = 0
    for r in rows:
        old = int(df.at[r, "age"])
        if 18 <= old <= 100:
            new_age = 18 + (old - 18 + rng.randint(5, 30)) % 63  # valid but wrong
            df.at[r, "age"] = new_age
            changed += int(new_age != old)
    log["inaccurate_age"] = int(changed)

    billing = clean[["customer_id", "email", "phone"]].copy()
    rows = pick(ERROR_RATES["inconsistent_phone"])
    for r in rows:
        billing.at[r, "phone"] = "05" + "".join(str(rng.randint(0, 9)) for _ in range(8))
    log["inconsistent_phone"] = len(rows)

    rows = pick(ERROR_RATES["duplicate_rows"])
    df = pd.concat([df, df.loc[rows]], ignore_index=True)
    log["duplicate_rows"] = len(rows)

    return df, billing, log


def main() -> None:
    rng = random.Random(SEED)
    DATA_DIR.mkdir(exist_ok=True)
    clean = build_clean(rng)
    dirty, billing, log = inject_errors(clean, rng)

    clean.to_csv(DATA_DIR / "customers_clean.csv", index=False)
    billing.to_csv(DATA_DIR / "customers_billing.csv", index=False)
    dirty.to_csv(DATA_DIR / "customers_v1.csv", index=False)
    log_out = {"seed": SEED, "customers": N_CUSTOMERS, "rows_in_dataset": len(dirty),
               "reference_date": REFERENCE_DATE.isoformat(), "error_rates": ERROR_RATES,
               "injected": log}
    (DATA_DIR / "injection_log.json").write_text(json.dumps(log_out, indent=2))
    print(f"Wrote {len(dirty)} rows to data/customers_v1.csv")
    print("Injected errors:", json.dumps(log))


if __name__ == "__main__":
    main()
