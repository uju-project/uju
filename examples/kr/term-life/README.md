# Korean term life example

A term life policy as it is sold in Korea, projected by month from issue to the end of cover. It is either level, with
one premium for the whole term, or renewable: priced again at the attained age each time its term ends, until an age
limit. At each renewal some policyholders decline, and a policy that lapses gets nothing.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`term_life/__init__.py`](term_life/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover both forms,
four rate classes, a shorter premium term, a form that returns the premiums at the end, cover for accidents, a premium
waiver, early payment to the terminally ill, and reinstatement after a lapse. `uju run` saves the cash flows of every
month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The premiums and the discounts of the rate classes come from public product disclosures. The lapse rates follow the
range that insurers disclose and a guideline of the supervisor. The mortality table is a fitted curve, not the Korean
experience table, which is not published. The expenses are assumptions. Replace all of them before using a number from
this model.

## Origin

The product, the formulas and the inputs come from `Term_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the ten policies, 21 columns were compared in every month, on Linux with an Intel
processor. Of the 57,960 values, 56,008 are the same to the last bit, and the rest differ by less than 1e-15 of the
largest value of the column, because Python's `sum` corrects rounding errors and uju adds plainly.
