# Korean immediate annuity example

A single premium annuity as it is sold in Korea, projected by month from issue to the last payment. LIFE pays as long as
the annuitant lives, and at least for a guaranteed number of years. CERTAIN pays for a fixed number of years.
INHERITANCE pays only interest and returns the premium at the end, or the account value and a death benefit to the heirs
before it.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`immediate_annuity/__init__.py`](immediate_annuity/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover the three
kinds, two guaranteed periods, a declared rate that falls to the guaranteed minimum, and the two ways an INHERITANCE
policy pays for returning the whole premium. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The charges and the guaranteed rates come from public product disclosures. The mortality table is a fitted curve, not
the Korean experience table, which is not published. The lapse rates and expenses are assumptions. Replace all of them
before using a number from this model.

## Origin

The product, the formulas and the inputs come from `Immediate_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the ten policies, 17 columns were compared in every month, on Linux with an Intel
processor. Of the 67,320 values, 53,724 are the same to the last bit, and the rest differ by less than 3e-15 of the
largest value of the column, because Python's `sum` corrects rounding errors and uju adds plainly.

The original starts both the survival and the persistency at the number of policies and multiplies the two. This model
applies `policy_count` once. The shipped policies have a count of one, so their values do not change.
