"""Writes the tables and policies of this example as parquet files under data/, from the CSV files in inputs/.

    uv run python make_data.py

A table is a parquet file whose index holds the key columns. Policies are a parquet file with one row per policy.
"""

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
TABLES = HERE / "data" / "tables"
POLICIES = HERE / "data" / "policies"

KEYS = {
    "mortality": ["sex", "age"],
    "incidence": ["cause", "sex", "point"],
    "lapse": ["basis"],
    "newborn": ["row"],
    "refund_growth": ["point"],
    "refund_end": ["point"],
}


def main() -> None:
    TABLES.mkdir(parents=True, exist_ok=True)
    POLICIES.mkdir(parents=True, exist_ok=True)

    for name, keys in KEYS.items():
        pd.read_csv(HERE / "inputs" / f"{name}.csv").set_index(keys).to_parquet(TABLES / f"{name}.parquet")
    pd.read_csv(HERE / "inputs" / "policies.csv").to_parquet(POLICIES / "policies.parquet")
    print(f"Wrote {TABLES} and {POLICIES}")


if __name__ == "__main__":
    main()
