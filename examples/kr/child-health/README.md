# Korean child health insurance example

A health policy for a child as it is sold in Korea, projected by month from issue to the age cover ends, as late as 110.
It can start before birth. It covers disability, cancer, stroke and heart disease, surgery, hospital days, fractures,
burns and liability to others. Premiums are waived after a serious diagnosis of the child, and on some policies when the
parent who pays dies or is disabled.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`child_health/__init__.py`](child_health/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover policies
before and after birth, a waiting period, halved benefits after issue, a wider definition of stroke and heart disease, a
premium discount, a second benefit level, and three surrender value forms. `uju run` saves the cash flows of every
month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

One disability rate for each sex, the ratios of refund to premiums and some lapse rates come from public product
disclosures. The other rates of illness and injury are made up in the pattern of public statistics. The mortality table
is a fitted curve, not the Korean experience table, which is not published. The expenses are assumptions. Replace all of
them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `Child_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the ten policies, 26 columns were compared in every month, on Linux with an Intel
processor. Of the 276,380 values, 268,594 are the same to the last bit, and the rest differ by less than 1e-15 of the
largest value of the column, because the model adds up the costs in another order.
