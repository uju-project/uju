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

    pd.read_csv(HERE / "inputs" / "mortality.csv").set_index(["sex", "age"]).to_parquet(TABLES / "mortality.parquet")
    classes = pd.read_csv(HERE / "inputs" / "rate_classes.csv")
    classes.set_index(["rate_class", "sex"]).to_parquet(TABLES / "rate_classes.parquet")

    # An age and term without a published premium is priced from the anchor of its form and sex.
    premiums = pd.read_csv(HERE / "inputs" / "premiums.csv")
    anchors = premiums[premiums["is_anchor"] == 1].drop(columns="is_anchor")
    anchors.set_index(["form", "sex"]).to_parquet(TABLES / "anchors.parquet")
    published = premiums.drop(columns="is_anchor").set_index(["form", "sex", "age", "term"])
    published.to_parquet(TABLES / "published_premiums.parquet")

    pd.read_csv(HERE / "inputs" / "policies.csv").to_parquet(POLICIES / "policies.parquet")
    print(f"Wrote {TABLES} and {POLICIES}")


if __name__ == "__main__":
    main()
