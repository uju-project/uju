"""Writes the notes to value.

    uv run python make_data.py

The model reads a column with `self.policy_field("name")`. This model needs no tables.
"""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent / "data"


def main() -> None:
    (ROOT / "tables").mkdir(parents=True, exist_ok=True)
    (ROOT / "policies").mkdir(parents=True, exist_ok=True)

    notes = pd.DataFrame({"face": [100.0, 100.0, 100.0], "coupon": [0.06, 0.08, 0.10], "maturity": [36, 36, 24]})
    notes.to_parquet(ROOT / "policies" / "notes.parquet")
    print(f"Wrote {ROOT / 'policies' / 'notes.parquet'}")


if __name__ == "__main__":
    main()
