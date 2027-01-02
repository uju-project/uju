# US insurance products

Cash flow models of twelve products as they are sold in the United States. Each folder is a work folder of its own, with
the model in one file, its inputs as CSV files and a README.

| Folder | Product |
| :--- | :--- |
| [`term-life`](term-life) | Level term life, with the premium jump after the term |
| [`whole-life`](whole-life) | Whole life with dividends, and final expense policies |
| [`universal-life`](universal-life) | Universal life with a declared interest rate |
| [`guaranteed-universal-life`](guaranteed-universal-life) | Universal life with a no-lapse guarantee |
| [`indexed-universal-life`](indexed-universal-life) | Universal life credited with the return of a stock index |
| [`variable-universal-life`](variable-universal-life) | Universal life invested in funds |
| [`immediate-annuity`](immediate-annuity) | Single premium income for one life or two |
| [`deferred-income-annuity`](deferred-income-annuity) | Income for life that starts years later |
| [`fixed-deferred-annuity`](fixed-deferred-annuity) | Savings at a rate guaranteed for some years |
| [`fixed-indexed-annuity`](fixed-indexed-annuity) | Savings credited with an index return, with a lifetime income rider |
| [`registered-index-linked-annuity`](registered-index-linked-annuity) | Index terms with a buffer or a floor, valued with option prices |
| [`variable-annuity`](variable-annuity) | Funds with guaranteed lifetime income and death benefits |

Run one from its folder:

```console
cd examples/us/term-life
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju run                  # compile and run; results go to out/
```

The models come from the uslib library of [lifelib](https://github.com/lifelib-dev/lifelib), under the MIT license that
each folder keeps. Every model gives the values of the original, to the last bit or within rounding. Each README says how
they were compared and where the numbers come from. The mortality tables are illustrative curves, not the industry's
tables.
