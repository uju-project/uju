# Korean critical illness insurance example

Whole life insurance that pays part of the death benefit early, when a critical illness is diagnosed, as it is sold in
Korea. It is projected by month to age 110. After the illness no premium is due, and the rest is paid on death. The
death benefit is the largest of the face amount, the premiums paid and a multiple of the policy value, so what is left
to pay depends on the month of the illness.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`critical_illness/__init__.py`](critical_illness/__init__.py). The nine policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover early payments
of 50% and 80%, three surrender value forms, halved payments in the first year for breast cancer or for every illness, a
policy loan, and lower expected rates than the tables'. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The illness rates of a few ages and some death rates come from a public product disclosure. The rest of both tables is a
fitted curve, not the Korean experience table, which is not published. The lapse rates and expenses are assumptions.
Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `CI_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the nine policies, 25 columns were compared in every month, on Linux with an Intel
processor. Of the 193,200 values, 179,818 are the same to the last bit, and the rest differ by less than 1e-14 of the
largest value of the column, because Python's `sum` corrects rounding errors and uju adds plainly, and a few formulas
are written in another order.
