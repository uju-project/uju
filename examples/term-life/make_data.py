"""Writes the sample inputs of this example: a mortality table and three policies.

    uv run python make_data.py

A table is a parquet file whose index holds the key columns. Policies are a parquet file with one
row per policy; the model reads a column with `self.policy_field("name")`.
"""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent / "data"


def main() -> None:
    (ROOT / "tables").mkdir(parents=True, exist_ok=True)
    (ROOT / "policies").mkdir(parents=True, exist_ok=True)

    ages = list(range(20, 81))
    mortality = pd.DataFrame({"age": ages, "qx": [0.0005 * 1.09 ** (age - 20) for age in ages]})
    mortality.set_index("age").to_parquet(ROOT / "tables" / "mortality.parquet")

    policies = pd.DataFrame(
        {
            "age": [30, 45, 60],
            "term_months": [240, 180, 120],
            "face_amount": [100_000.0, 200_000.0, 50_000.0],
            "premium": [8.0, 60.0, 55.0],
        }
    )
    policies.to_parquet(ROOT / "policies" / "policies.parquet")
    print(f"Wrote {ROOT / 'tables' / 'mortality.parquet'} and {ROOT / 'policies' / 'policies.parquet'}")


if __name__ == "__main__":
    main()
