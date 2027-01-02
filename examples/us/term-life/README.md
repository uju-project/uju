# US term life example

A US level term life policy, projected by month from issue to age 95. The premium is level for the first 10, 15, 20 or
30 years. After that the policy can be kept without new underwriting, at a premium that jumps and then rises every year.
Most policyholders lapse at the jump, and those who stay are in poorer health than average, so both the lapse rate and
the mortality after the level term depend on its size.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`term_life/__init__.py`](term_life/__init__.py). It runs the two policies in
[`inputs/policies.csv`](inputs/policies.csv). One computes the rise in mortality after the level term from the size of
the premium jump, and the other sets it by hand. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. The right to convert to a permanent policy
is left out, because the library sets its rate to zero.

Some premium rates come from a public rate sheet, and the others are interpolated between them. The mortality table is
an illustrative curve, not one of the industry's tables. The lapse rates, the rate classes and the expenses are
assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `Term_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
two policies, 7 columns were compared in every month, on Linux with an Intel processor. Of the 10,080 values, 10,030 are
the same to the last bit, and the rest differ by less than 1e-16 of the largest value of the column, because some
formulas are written in another order.

Unlike the original, this model multiplies the acquisition cost by `policy_count`. The shipped policies have a count
of one, so their values do not change.
