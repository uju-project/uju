# US variable universal life example

US variable universal life, projected by month from the valuation date to age 121. Premiums are invested in an equity
fund, a bond fund and a fixed account, in shares the policyholder chose at issue. The funds belong to a separate account
and their returns go to the policyholder, less the fund expenses and a charge for mortality and expense risk. Every
month the insurer takes its fee and the cost of insurance out of all three in proportion. The death benefit is the face
amount (LEVEL) or the face amount plus the account value (INCREASING), and never less than a multiple of the account
value, so that the policy counts as life insurance for tax.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`variable_universal_life/__init__.py`](variable_universal_life/__init__.py). It runs the three
policies in [`inputs/policies.csv`](inputs/policies.csv). They cover a level and an increasing death benefit, three
mixes of funds, two scenarios, and a policy ten years after issue with a loan. `uju run` saves the cash flows of every
month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Options of the library that no policy uses
are left out: withdrawals, and premiums and lapse rates that follow the account value. The fourth policy of the original
is left out too, because it repeats the first one with two numbers set by hand.

The multiples that keep the policy life insurance come from public filings and tax law. The mortality table is an
illustrative curve, not one of the industry's tables. So are nearly all cost of insurance rates. The returns, the lapse
rates and the expenses are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from the variable universal life model in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
three policies, 20 columns were compared in every month, on Linux with an Intel processor. Of the 52,560 values, 28,269
are the same to the last bit, and the rest differ by less than 1e-12 of the largest value of the column, because some
formulas are written in another order.
