# US deferred income annuity example

A US deferred income annuity, projected by month from issue to age 120. The policyholder pays one premium or two and
gets an income for life from a date chosen at issue, often 20 years later. Each premium buys income at a rate that is
set when it is paid. There is no account value. On a death before the income starts the premiums can be returned, and
the income can have a guarantee of its own: a number of years, or the return of the premiums as income
(INSTALLMENT_REFUND) or in cash (CASH_REFUND). The policyholder can also move the start date, take five months of income
early, or take the guaranteed payments as a lump sum.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`deferred_income_annuity/__init__.py`](deferred_income_annuity/__init__.py). It runs the
seventeen policies in [`inputs/policies.csv`](inputs/policies.csv). They cover every guarantee, one life and two, a
second premium, a yearly increase, a start date that is moved, five months of income taken early, and guaranteed
payments taken as a lump sum. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. The limits that tax law sets on such a
contract within a retirement plan are left out. They do not change a cash flow here.

The mortality table is an illustrative curve, not one of the industry's tables. So is the scale by which mortality
improves. Some income rates are examples from the library's notes, and the others are computed from the mortality table.
The expenses are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `DIA_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
seventeen policies, 10 columns were compared in every month, on Linux with an Intel processor, and all 122,400 values
are the same to the last bit.
