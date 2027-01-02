# Korean variable annuity example

A variable annuity as it is sold in Korea, projected by month from issue to age 120. Premiums go into a bond fund and an
equity fund. A death before the annuity starts pays at least the premiums paid, and most policies have the same
guarantee when the annuity starts. The annuity is for life with ten guaranteed years.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`variable_annuity/__init__.py`](variable_annuity/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover low, base and
high returns, three fund mixes, a policy without the guarantee at the start of the annuity, extra premiums and yearly
withdrawals. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital. The returns
are constant, so the model gives the cost of a guarantee on one path only. It does not value the guarantees.

The charges, the commissions and the lapse level come from public product disclosures. The returns are the three
constant rates an illustration has to show, before the management fee. The mortality table is a fitted curve, not the
Korean experience table, which is not published. The expenses are assumptions. Replace all of them before using a number
from this model.

## Origin

The product, the formulas and the inputs come from `VA_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the ten policies, 20 columns were compared in every month, on Linux with an Intel
processor. Of the 179,280 values, 178,706 are the same to the last bit, and the rest differ by less than 1e-15 of the
largest value of the column, because the share of the equity fund is computed from the share of the bond fund.
