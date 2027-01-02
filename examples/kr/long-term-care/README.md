# Korean long-term care insurance example

A long-term care policy as it is sold in Korea, projected by month from issue to the age cover ends. It pays when the
public long-term care system certifies the policyholder in the benefit grade or a more severe one: a lump sum, and a
monthly annuity for up to ten years. The rates of entry into care are solved from the share of people in care at each
age.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`long_term_care/__init__.py`](long_term_care/__init__.py). The nine policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover every benefit
grade, a lump sum alone, annuities of five and ten years, a rider for dementia, a longer waiting period, and three
surrender value forms. `uju run` saves the cash flows of every month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The shares of people in care and with dementia come from public statistics. The rates that set how entry into care falls
below age 65 and the ratios of refund to premiums come from public product disclosures. The mortality table is a fitted
curve, not the Korean experience table, which is not published. The death rates in care, the lapse rates and the
expenses are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `LTC_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the nine policies, 22 columns were compared in every month, on Linux with an Intel
processor. Of the 97,878 values, 92,607 are the same to the last bit, and the rest differ by less than 1e-15 of the
largest value of the column, because the model adds up the annuities in another order.

Unlike the original, this model multiplies the acquisition cost and the first commission by `policy_count`. The
shipped policies have a count of one, so their values do not change.
