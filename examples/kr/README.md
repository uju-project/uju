# Korean insurance products

Cash flow models of ten products as they are sold in Korea. Each folder is a work folder of its own, with the model in one
file, its inputs as CSV files and a README.

| Folder | Product |
| :--- | :--- |
| [`whole-life`](whole-life) | Whole life, with low and no surrender value forms |
| [`term-life`](term-life) | Term life, level or renewable |
| [`immediate-annuity`](immediate-annuity) | Single premium annuity: for life, for a fixed term, or returning the premium |
| [`pension-savings`](pension-savings) | Tax-favoured pension savings |
| [`variable-annuity`](variable-annuity) | Variable annuity with guaranteed minimum benefits |
| [`cancer-insurance`](cancer-insurance) | Lump sums by the tier of a cancer, and care riders |
| [`critical-illness`](critical-illness) | Whole life that pays part of the death benefit early |
| [`medical-indemnity`](medical-indemnity) | Medical costs that patients pay themselves |
| [`long-term-care`](long-term-care) | Lump sum and annuity by grade of care |
| [`child-health`](child-health) | Health cover for a child, from before birth |

Run one from its folder:

```console
cd examples/kr/whole-life
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju run                  # compile and run; results go to out/
```

The models come from the krlib library of [lifelib](https://github.com/lifelib-dev/lifelib), under the MIT license that
each folder keeps. Every model gives the values of the original, to the last bit or within rounding. Each README says how
they were compared and where the numbers come from. The mortality tables are not the Korean experience tables, which are
not published.
