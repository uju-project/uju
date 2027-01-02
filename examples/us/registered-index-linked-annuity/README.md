# US registered index-linked annuity example

A US registered index-linked annuity, projected by month from issue to age 90. The premium goes into an index option, a
term of one or more years. At the end of a term it earns an amount that depends on how far a stock index has moved since
the term began: the index return up to a cap, or a fixed step or edge. A buffer takes the first part of a loss, and with
a floor the loss stops there instead. At the end of a term most of the amount starts a new term, and a part moves to an
account with a fixed rate.

Before the end of a term the amount is worth its interim value. Like the insurer's own hedge, it is a bond that pays the
amount back at the end of the term and a set of options on the index, which are valued with the Black-Scholes formula.
Withdrawals, surrenders and death benefits before the end of a term are all based on it.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`registered_index_linked_annuity/__init__.py`](registered_index_linked_annuity/__init__.py). It
runs the fifteen policies in [`inputs/policies.csv`](inputs/policies.csv). They cover a cap, a floor, a step and an
edge, terms of one and six years, a policy without a cap, a cap that is set again at each term, four ways of computing
the interim value, and withdrawals with and without a charge. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. An account that holds money between terms
is left out, because nothing goes into it. The index follows one path in each scenario, and the interest rate and the
volatility in the option prices never change.

The surrender charges and the lowest caps the insurer may set come from public contract filings. The mortality table is
an illustrative curve, not one of the industry's tables. The market, the lapse rates and the expenses are assumptions.
Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `RILA_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
fifteen policies, 20 columns were compared in every month, on Linux with an Intel processor. Of the 58,800 values,
38,127 are the same to the last bit, and the rest differ by less than 1e-14 of the largest value of the column, because
the option prices use the formulas of uju's own library.
