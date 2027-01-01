# Worst-of note example

A model written from scratch, without tables. It values three structured notes on the worst of three assets by
simulating 20,000 paths of the asset prices.

```console
uv sync                         # install uju
uv run python make_data.py      # write the notes under data/
uv run uju check                # analyze the model without running it
uv run uju run                  # compile and run; results go to out/
```

The model is one file, [`worst_of_note/__init__.py`](worst_of_note/__init__.py). It shows what the term life example
does not need:

- functions of your own, written with `def` next to the class (`barrier`, `redemption`),
- definitions that return arrays and compute them as in NumPy (`prices`),
- the function library of uju: `cholesky`, `random_normal` and `call_price`,
- one scenario per simulated path.

## Results

The value of a note is its average over the scenarios.

```python
import pandas as pd

print(pd.read_parquet("out/1/notes.by_policy.parquet"))
```

| Note | `note_value` |
| --- | --- |
| 6 % coupon, 36 months | 93.91 |
| 8 % coupon, 36 months | 95.92 |
| 10 % coupon, 24 months | 101.64 |

The random numbers are fixed by a seed, so every run gives the same values. The error of a simulation falls with the
square root of the number of paths: 20,000 paths leave about 0.15 here. Change `num_scenarios` in
[`uju.toml`](uju.toml) and run again to see it.

`call_payment` and `call_formula` check the simulation. The first is the average discounted payment of a call option on
the first asset, the second its Black-Scholes price. They are 0.1955 and 0.1916, two standard errors apart.
