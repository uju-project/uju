# Korean cancer insurance example

A cancer policy as it is sold in Korea, projected by month from issue to the age cover ends. It pays a lump sum on the
first diagnosis, by the tier of the cancer, and riders pay for days in hospital, surgery and treatment. Policies are
healthy, after a minor cancer, or after a general cancer, and the last two are split by year since the diagnosis.

```console
uv sync                         # install uju
uv run python make_data.py      # write the tables and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`cancer_insurance/__init__.py`](cancer_insurance/__init__.py). The ten policies in
[`inputs/policies.csv`](inputs/policies.csv) turn each option of the product on at least once. They cover a waiting
period, halved benefits after issue, premiums for a fixed term or to the end of cover, policies with and without each
rider, and the forms with and without a surrender value while premiums are paid. `uju run` saves the cash flows of every
month.

## What the model leaves out

It computes undiscounted cash flows only: no reserve, no contractual service margin and no required capital.

The incidence rates come from the reference rates that the Korea Insurance Development Institute publishes. The premiums
come from public product disclosures. The mortality table is a fitted curve, not the Korean experience table, which is
not published. The death rates after a diagnosis are set to fit public survival statistics. The rates of care after a
diagnosis, the lapse rates and the expenses are assumptions. Replace all of them before using a number from this model.

## Origin

The product, the formulas and the inputs come from `Cancer_KR_S` in the krlib library of
[lifelib](https://github.com/lifelib-dev/lifelib), at commit `21d2584` of 29 December 2026, under the [MIT
license](LICENSE-lifelib.txt). Its `technical-notes.md` and `sources.md` give the source of each rule and number. The
library calls itself a draft, so it may change.

The names were rewritten and the formulas rearranged for uju. The checks, the reporting tables and the parts that do not
change a cash flow were left out. For the ten policies, 27 columns were compared in every month, on Linux with an Intel
processor. Of the 189,810 values, 180,072 are the same to the last bit, and the rest differ by less than 1e-15 of the
largest value of the column, because Python's `sum` corrects rounding errors and uju adds plainly.

Unlike the original, this model multiplies the acquisition cost and the first commission by `policy_count`. The
shipped policies have a count of one, so their values do not change.
