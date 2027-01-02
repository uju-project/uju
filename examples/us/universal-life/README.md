# US universal life example

US universal life, projected by month from the valuation date to the end of the mortality table. Premiums go into an
account that earns interest. Every month the insurer takes a fee and the cost of insurance out of it, which is charged
on the part of the death benefit that the account does not cover. The death benefit is the face amount (LEVEL) or the
face amount plus the account value (INCREASING), and never less than a multiple of the account value, so that the policy
counts as life insurance for tax. A surrender pays the account value less a surrender charge.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`universal_life/__init__.py`](universal_life/__init__.py). It runs the three policies in
[`inputs/policies.csv`](inputs/policies.csv). They cover a level and an increasing death benefit, and a policy ten years
after issue with a loan. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Options of the library that no policy uses
are left out: withdrawals, premiums set to reach a target, and lapse rates that follow interest rates. As in the
original, a policy whose account has run out stays in force.

Some cost of insurance rates come from a public filing, and the others are interpolated between them. The multiples that
keep the policy life insurance come from tax law. The mortality table is an illustrative curve, not one of the
industry's tables. The lapse rates, the rate classes and the expenses are assumptions. Replace all of them before using
a number from this model.

## Origin

The product, the formulas and the inputs come from `UL_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
three policies, 22 columns were compared in every month, on Linux with an Intel processor, and all 65,472 values are the
same to the last bit.
