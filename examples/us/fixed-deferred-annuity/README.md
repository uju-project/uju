# US multi-year guaranteed annuity example

A US multi-year guaranteed annuity, projected by month from issue to age 100. A single premium earns an interest rate
that is guaranteed for some years. At the end of that period either a new one begins at the rate of the day, or the rate
is declared every year. Each new period opens with a month in which the policyholder can leave without a charge, and
that is when most of them do. At other times a surrender pays the account value less a surrender charge, plus or minus a
market value adjustment for the change in interest rates since the period began. It never pays less than a floor that
the law sets.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`fixed_deferred_annuity/__init__.py`](fixed_deferred_annuity/__init__.py). It runs the seven
policies in [`inputs/policies.csv`](inputs/policies.csv). They cover periods that renew and a rate that is declared
every year, two rules for free withdrawals, three forms of the market value adjustment, every limit on it, and
withdrawals within and above the free amount. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. The tax basis and a yearly charge on the
floor are left out. Each scenario holds one level of interest rates, so nothing here follows a path of rates.

The surrender charges and the table of adjustment factors come from public contract filings. The mortality table is an
illustrative curve, not one of the industry's tables. The interest rates, the lapse rates and the expenses are
assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `MYGA_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
seven policies, 23 columns were compared in every month, on Linux with an Intel processor, and all 77,280 values are the
same to the last bit.
