# Term life example

A small model you can run in a minute. It projects three term life policies for 20 years and
computes, for each policy, the present value of future claims less future premiums.

```console
uv sync                         # install uju
uv run python make_data.py      # write the sample table and policies under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`term_life/__init__.py`](term_life/__init__.py). What to compute and where
the inputs are is in [`uju.toml`](uju.toml).

`uju run` writes three parquet files per policy file under `out/1/`:

| File | One row per | Holds |
| --- | --- | --- |
| `policies.by_policy.parquet` | policy | each saved value, averaged over scenarios |
| `policies.by_scenario.parquet` | scenario | each saved value, summed over policies |
| `policies.by_month.parquet` | month | the time series of each saved variable, averaged over scenarios and summed over policies |

```python
import pandas as pd

print(pd.read_parquet("out/1/policies.by_policy.parquet")[["reserve"]])
```
