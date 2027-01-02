# Korean medical indemnity insurance example

Private medical insurance as it is sold in Korea, projected by month for ten years. It repays what patients pay
themselves: their share of care that national health insurance covers, and care that it does not cover. The premium
changes every year, and the part for uncovered care depends on last year's claims.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`medical_indemnity/__init__.py`](medical_indemnity/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover the main
contract alone, the rider with and without the three special services, lower limits, a patient outside national health
insurance, high use, high growth of costs, and policies that are suspended. `uju run` saves the cash flows of every
month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The limits, the patient's shares, the yearly ceiling on them and the spread of claims by size come from public rules and
statistics. The mortality table is a fitted curve, not the Korean experience table, which is not published. The rates of
use, the sizes of cost and the lapse rates are assumptions, set so that the first year's claims fit published loss
ratios. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `Medical_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the ten policies, 17 columns were compared in every month, on Linux with an Intel
processor. Of the 20,400 values, 19,517 are the same to the last bit, and the rest differ by less than 2e-15 of the
largest value of the column, because Python's `sum` corrects rounding errors and uju adds plainly.
