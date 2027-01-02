# Korean pension savings example

Tax-favoured pension savings as they are sold in Korea, projected by month from issue to the last annuity payment.
Premiums go into an account that earns a declared rate with a guaranteed minimum, and the account buys an annuity at the
start age. The model also follows the tax credit on the premiums and the tax on what is paid out.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`pension_savings/__init__.py`](pension_savings/__init__.py). The nine policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover annuities for
life and for a fixed number of years, extra premiums, a premium holiday, a policy loan, dividends, a guarantee of the
premiums paid, and a choice between two mortality tables when the annuity starts. `uju run` saves the cash flows of
every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The charges, the guaranteed rates and the tax rules come from public product disclosures and the law. The mortality
tables are fitted curves, not the Korean experience tables, which are not published. The lapse rates and expenses are
assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `Pension_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the nine policies, each of the 24 columns compared has the same value in every
month, to the last bit, on Linux with an Intel processor.
