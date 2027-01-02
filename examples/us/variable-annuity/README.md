# US variable annuity example

A US variable annuity with two riders, a lifetime income and a death benefit, projected by month to age 120. The premium
is invested in a stock fund and a bond fund, and the policyholder carries the investment risk. The riders guarantee a
minimum all the same, and each has a base of its own, an amount that exists only to calculate the guarantee.

- The lifetime income rider lets the policyholder withdraw a share of the income base every year for life. The base gets
  a bonus in years without a withdrawal and steps up to the account value when that is higher. When the account value
  has run out, the insurer goes on paying the income. Taking more in a year cuts the base and the income.
- The death benefit rider pays at least the death base: the premiums less withdrawals, the highest account value of a
  policy anniversary, or the premiums grown at a yearly rate.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`variable_annuity/__init__.py`](variable_annuity/__init__.py). It runs the nine policies in
[`inputs/policies.csv`](inputs/policies.csv). They cover the three death benefits, two ways of stepping up the income
base, three rules for the rider fee, growth linked to the Treasury yield, a withdrawal above the income, a later
premium, and two policies that never withdraw. In all but one the account value runs out before age 120. `uju run` saves
the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Riders that do not last for life and a
second guarantee of the income base, which never applies to these policies, are left out. So are premium tax and
commissions, which the library sets to zero. The funds follow one path in each scenario, so the model gives the cost of
a guarantee on that path only. It does not value the guarantees.

The surrender charges, the rider fees and the income rates come from public contract filings and rate sheets. The
mortality table is an illustrative curve, not one of the industry's tables. The returns, the lapse rates and the
expenses are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `VA_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
nine policies, 22 columns were compared in every month, on Linux with an Intel processor. Of the 141,988 values, 82,875
are the same to the last bit, and the rest differ by less than 1e-12 of the largest value of the column, because some
formulas are written in another order.
