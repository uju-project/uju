"""Writes the tables and policies of this example as parquet files under data/, from the CSV files in inputs/.

    uv run python make_data.py

A table is a parquet file whose index holds the key columns. Policies are a parquet file with one row per policy.
"""

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
TABLES = HERE / "data" / "tables"
POLICIES = HERE / "data" / "policies"


def main() -> None:
    TABLES.mkdir(parents=True, exist_ok=True)
    POLICIES.mkdir(parents=True, exist_ok=True)

    mortality = pd.read_csv(HERE / "inputs" / "mortality.csv")
    mortality.set_index(["sex", "age"]).to_parquet(TABLES / "mortality.parquet")
    mortality.groupby("sex")[["age"]].max().to_parquet(TABLES / "last_age.parquet")
    pd.read_csv(HERE / "inputs" / "lapse.csv").set_index("basis").to_parquet(TABLES / "lapse.parquet")

    pd.read_csv(HERE / "inputs" / "policies.csv").to_parquet(POLICIES / "policies.parquet")
    print(f"Wrote {TABLES} and {POLICIES}")


if __name__ == "__main__":
    main()
