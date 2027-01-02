# US fixed indexed annuity example

A US fixed indexed annuity with a lifetime income rider, projected by month from the valuation date to age 120. The
account value earns the return of a stock index over each policy year, up to a cap and never less than zero, and a part
of it can earn a fixed rate instead. The rider keeps a second amount, the benefit base, which grows by a set rate and by
a multiple of the interest credited, and never falls behind the account value. From an age the policyholder chose, the
rider pays a share of the benefit base every year for life. When the account value has run out through these payments
alone, the insurer goes on paying them. Taking more than that cuts the base, and can end the policy.

Interest on the index, the rider charge and withdrawals all fall at the end of a policy year. A surrender before that
pays the account value less a surrender charge and the part of the premium bonus that has not vested, with a market
value adjustment, and at least a floor that the law sets.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`fixed_indexed_annuity/__init__.py`](fixed_indexed_annuity/__init__.py). It runs the nine
policies in [`inputs/policies.csv`](inputs/policies.csv). They cover policies with and without the rider, three ways the
benefit base grows, two ways of crediting the index, a part with a fixed rate, one life and two, income that starts
late, and withdrawals above the lifetime income. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve and no required capital. Options of the library that no policy uses
are left out: other ways of crediting the index, premium tax and a yearly charge on the floor. The index follows one
path, so the model gives the cost of the guarantee on that path only. It does not value the guarantee.

The surrender charges, the growth of the benefit base and most income rates come from public contract filings. The
mortality table is an illustrative curve, not one of the industry's tables. The index, the lapse rates and the expenses
are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `FIA_US_S` in the uslib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks and the reporting tables were left out. For the
nine policies, 28 columns were compared in every month, on Linux with an Intel processor, and all 171,360 values are the
same to the last bit.
