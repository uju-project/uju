# US indexed universal life example

US indexed universal life, projected by month from issue to age 121. What is left of the premiums after the monthly
charges goes into segments of one year. A segment earns no interest while it runs. At its end it is credited with the
return of a stock index over the year, but not more than a cap and not less than zero, and its balance is invested in a
new segment. A share of the money can stay in a fixed account at a declared rate instead. Withdrawals, loans and charges
come out of the fixed account first, and then out of the segments. For the first years the policy cannot lapse if the
premiums paid keep up with a set minimum.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`indexed_universal_life/__init__.py`](indexed_universal_life/__init__.py). It runs the five
policies in [`inputs/policies.csv`](inputs/policies.csv). They cover a level and an increasing death benefit, yearly and
monthly premiums, money in the index and in the fixed account, and a policy with yearly withdrawals and loans. `uju run`
saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. The same projection with the guaranteed
charges and the tests of tax law are left out. The index grows at a constant rate.

The multiples that keep the policy life insurance come from tax law. The mortality table is an illustrative curve, not
one of the industry's tables. So are the cost of insurance rates. The cap, the lapse rates and the expenses are
assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `IUL_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
five policies, 25 columns were compared in every month, on Linux with an Intel processor. Of the 114,000 values, 88,521
are the same to the last bit, and the rest differ by less than 1e-14 of the largest value of the column, because
Python's `sum` corrects rounding errors and uju adds plainly, and the segments are kept in another form.
