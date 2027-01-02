# US whole life example

US whole life policies, projected by month from the valuation date to age 100. A policy is either participating or a
small final expense policy. A participating policy earns a dividend on every anniversary, from the interest, mortality
and expenses that turned out better than the guarantees. The policyholder takes it in cash, leaves it on deposit, pays
premiums with it, or buys paid-up additions that earn cover and cash value of their own. A final expense policy pays no
dividend, and the graded form returns the premiums with interest instead of the face amount on a natural death in the
first two years.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`whole_life/__init__.py`](whole_life/__init__.py). It runs the fifteen policies in
[`inputs/policies.csv`](inputs/policies.csv). They cover the five uses of a dividend, a rider that buys more additions,
a blend with term cover, policy loans, a policy paid up in ten years, monthly premiums, and final expense policies with
level and graded benefits. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Options of the library that no policy uses
are left out: lapse rates that follow interest rates, dividends that replace the whole premium, dividends on the
additions themselves, and a loan on the valuation date.

The premium rates come from public rate sheets. The mortality table is an illustrative curve, not one of the industry's
tables. The cash values and the net premiums are computed from it. The dividend scale, the lapse rates and the expenses
are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `WholeLife_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
fifteen policies, 23 columns were compared in every month, on Linux with an Intel processor. Of the 208,656 values,
208,190 are the same to the last bit, and the rest differ by less than 1e-15 of the largest value of the column, because
some formulas are written in another order.
