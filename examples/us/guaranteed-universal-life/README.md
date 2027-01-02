# US universal life with a no-lapse guarantee example

US universal life with a no-lapse guarantee, projected by month from the valuation date to age 121. The policy has an
account as any universal life policy, but it is sold for its guarantee. A second account, which the policyholder never
receives, is kept on better terms: lower charges and a higher interest rate. As long as that one is above zero the
policy stays in force, even when the account value has run out, and the insurer gives up the charges it can no longer
take. Once both are empty the policy ends after a grace period. On some policies the policyholder can hand the policy
back on two anniversaries and get a share of the premiums.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`guaranteed_universal_life/__init__.py`](guaranteed_universal_life/__init__.py). It runs the
four policies in [`inputs/policies.csv`](inputs/policies.csv). They cover a single premium and yearly premiums, a
guarantee for life and one to age 90, the return of part of the premiums, and a policy 25 years after issue. `uju run`
saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Options of the library that no policy uses
are left out: loans, withdrawals, premiums for ten years only, and the search for the lowest premium that keeps the
guarantee.

The multiples that keep the policy life insurance come from tax law, and the share of the premiums that is returned from
a public filing. The mortality table is an illustrative curve, not one of the industry's tables. The cost of insurance,
the lapse rates and the expenses are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `ULSG_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
four policies, 20 columns were compared in every month, on Linux with an Intel processor. Of the 52,560 values, 52,557
are the same to the last bit, and the rest differ by less than 1e-15 of the largest value of the column, because some
formulas are written in another order.
