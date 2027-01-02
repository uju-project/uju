# Korean whole life example

A whole life policy as it is sold in Korea, projected by month from issue to age 115. The death benefit is level for life
and premiums are paid for a fixed number of years. On the forms with a low or no surrender value, a policy that is
surrendered while premiums are paid gets only a fraction of the standard value, or nothing. The day it is paid up, the
value steps up to the full amount.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`whole_life/__init__.py`](whole_life/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) differ in age, premium term and surrender value form, and each option of the
product is on in at least one of them: a policy loan, a premium waiver on disability, a persistency bonus, a declared
crediting rate, a reduction of the cover, and reinstatement after a lapse.

`uju run` saves the net cash flow of every month and, at the end of each policy year, the surrender value and its ratio to
the premiums paid. Every month of a saved variable, summed over the policies, is in `out/1/policies.by_month.parquet`.

```python
import pandas as pd

values = pd.read_parquet("out/1/policies.by_policy.parquet")
print(values[["surrender_value(227)", "surrender_value(239)"]])  # the ends of policy years 19 and 20
```

## Compare with plain Python

[`compare_with_python.py`](compare_with_python.py) runs the same definitions as an ordinary Python class and as
`uju run`, on these policies repeated to 10,000, and prints both times. It takes a few minutes.

```console
uv run python compare_with_python.py
```

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital. The mortality
table, the lapse rates and the expenses are made up for demonstration. The mortality table is not the Korean experience
table, which is not published. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `WholeLife_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the
[MIT license](LICENSE-lifelib.txt). Its `technical-notes.md` gives the source of each rule. The library calls itself a
draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the premium rule that
does not feed the cash flows were left out. For the ten policies, each of the 16 columns both models report has the same
value in every month, to the last bit, on Linux with an Intel processor.
