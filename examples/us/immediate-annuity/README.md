# US immediate annuity example

A US single premium immediate annuity, projected by month from the first payment month to age 120. The premium is paid
once and the income starts in the first month. It lasts for life, for one life or two, and can have a guarantee:
payments for a certain number of years, payments until the premium is returned (INSTALLMENT_REFUND), or the rest of the
premium in cash on death (CASH_REFUND). With two lives the income is cut to a share of itself when either of them dies,
or only when the first one does.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`immediate_annuity/__init__.py`](immediate_annuity/__init__.py). It runs the fifteen policies in
[`inputs/policies.csv`](inputs/policies.csv). They cover one life and two, both ways of cutting the income after a
death, every guarantee, payments every month and every quarter, and a yearly increase. Ten of them show what one
contract pays when its people die in a given month. The other five are weighted with death rates. `uju run` saves the
cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Options of the library that no policy uses
are left out: taking the rest of the payments in cash, better terms for people in poor health, and premium tax.

The mortality table is an illustrative curve, not one of the industry's tables. So is the scale by which mortality
improves. The income per premium and the expenses are assumptions. Replace all of them before using a number from this
model.

## Origin

The product, the formulas and the inputs come from `SPIA_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
fifteen policies, 9 columns were compared in every month, on Linux with an Intel processor, and all 91,692 values are
the same to the last bit.
