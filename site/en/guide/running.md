# Running and results

## A run in one command

```console
uv run uju run
```

`uju run` reads `[run]` of `uju.toml`, finds the model, builds it if the cache has no build for this
combination, and computes every policy, scenario and run id. The settings it needs:

```toml
[run]
valuation_year = 2026
valuation_month = 12
projection_months = 240
table_dirs = ['data/tables']
policy_dir = 'data/policies'
out_dir = 'out'
run_ids = [1]
num_scenarios = 1

[[run.vars]]
name = "reserve"
time = 0

[[run.vars]]
name = "net_cash_flow"
range = { start = 0, end = 228, step = 12 }
```

`[[run.vars]]` lists what to save. Each entry names a time method and exactly one of `time`, `times`
(a list) or `range` (`start`, `end`, `step`). `time = 0` is the valuation date. A variable can have
several entries, and a time given more than once is saved once. For one run you can override the list on
the command line:

```console
uv run uju run --vars "reserve,net_cash_flow(0:228:12)"
```

A range on the command line includes both ends. The full list of settings is in
[Settings](../reference/config.md).

## What a run writes

```text
out/
  run.log                         the log of the whole run
  shard.json                      what this run covered; uju merge and uju retry read it
  1/                              one folder per run id
    run.log
    policies.by_policy.parquet
    policies.by_scenario.parquet
    policies.by_month.parquet
```

A run with `--jobs` keeps the log of each worker as `worker-logs/<worker>.log` and writes no `run.log` per
run id. `uju retry` adds `retry.log`, or `retry.<run id>.log` per run id when there are several.

There are three files per policy file.

| File | One row per | Holds |
| --- | --- | --- |
| `by_policy` | policy | each saved value, averaged over scenarios |
| `by_scenario` | scenario | each saved value, summed over policies |
| `by_month` | month after the valuation date | the time series of each saved variable, summed over policies and averaged over scenarios |

```python
import pandas as pd

print(pd.read_parquet("out/1/policies.by_policy.parquet"))
```

### Groups

`[run] group_by` names policy columns. Policies with the same values are added into one row of
`by_scenario` and `by_month`, and the group values become the first index levels of all three files.

```toml
[run]
group_by = ['plan']
```

### Excel and CSV

```console
uv run uju export out --out out/result.xlsx      # one workbook, one sheet per output
uv run uju export out --out out/csv/result.csv   # one CSV file per output
```

## When a policy fails

An exception in one policy does not stop the run. The policy is recorded under `failed_policies` in
`shard.json` with its file (`file`), its row in that file (`policy_id`) and the exception (`error`). Its
`by_policy` row is NaN, and it is left out of the sums. The run ends with exit code 3.

1. Trace the policy on the Python path: `uv run uju inspect policy 1234`. It prints the first exception
   and the line in your model. The record gives the row within its file, and `uju inspect policy` counts
   over all files, so for a file other than the first add the rows of the files before it
   ([how the numbers differ](checking.md#inspect-policy)).
2. Fix the cause, for example a missing row in a table.
3. Compute only the failed policies again and repair the folder in place:

    ```console
    uv run uju retry out
    ```

`uju retry` refuses to start if the model or the settings differ from the run that made the folder, so
repaired values never mix two models.

## All cores of one machine

```console
uv run uju run --jobs        # as many workers as cores and memory allow
uv run uju run --jobs 8      # eight workers
```

The run is cut into small shards. Each worker loads the model, the tables and the engine once and then
takes shards one at a time; at the end the shards are merged. If a worker dies, the other shards finish,
and uju prints the commands that compute the lost shards and merge everything.

## Splitting a run yourself

```console
uv run uju run --policies 0:50000 --out out/a
uv run uju run --policies 50000: --out out/b
uv run uju merge out/a out/b --out out/all
```

Ranges are 0-based and half-open, `[start, stop)`. `--policies` counts policies across all files of
`policy_dir` in file name order; `--scenarios` counts scenarios. Policy and scenario numbers keep their
absolute values in every shard, so a model that reads `self.policy_id` gets the same value either way.

Every result is a sum, so the shards add up to the full run (the totals up to rounding: see
[Comparing two results](#comparing-two-results)). `uju merge` checks that the shards cover the
range with no gap and no overlap, and that they were computed with the same model, tables and valuation
date; otherwise it stops without writing. [ujucluster](../ujucluster.md) does this splitting across
machines.

## Comparing two results {#comparing-two-results}

```console
uv run uju compare out/new out/ref
```

`by_policy` must be byte-identical; `by_scenario` and `by_month` are compared with a relative tolerance of
1e-12. `--rtol` and `--atol` set one rule for all three. The exit code is 0 when everything is within the
rule and 1 otherwise, so `uju compare` can be the gate of a model change.

`by_scenario` and `by_month` are running sums, so two results of the same run that were split differently
(`--jobs`, `--policies`, `--scenarios`, a retry) differ by rounding, and the difference grows with the
number of values added (policies × scenarios). Measured against a run in one piece, it was about 1e-15 to
1e-13 for thousands to hundreds of thousands of policies with one scenario, and about 1e-12 to 1e-10 with
20,000 scenarios, which is outside the default rule. Compare such runs with a wider tolerance:

```console
uv run uju compare out/jobs out/serial --rtol 1e-9
```

A run split by policy keeps `by_policy` byte-identical. In a run split by scenario each `by_policy` row
is itself a sum of shards, so it needs `--rtol` too.

## Publishing a model

A model that other people run is published into a version folder.

```console
uv run uju --model my-model publish --out \\server\models
```

- The version is `__version__` in the package `__init__.py`. Raise it and commit before publishing.
- The release notes are the section of that version in `CHANGELOG.md`; without one nothing is published.
- The package is copied as a whole and a `publish.json` records the hash of every file. A version folder
  that already has a publication is never overwritten.

A work folder then points to it:

```toml
[model]
path = '\\server\models\1.2.0'
```

`uju run` checks the files against `publish.json` and stops if one differs. The first run of a
combination builds into the local cache; later runs reuse it.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Done. |
| 1 | An error: wrong settings, a model that cannot be built, outputs that differ. |
| 2 | A usage error on the command line. |
| 3 | Done, but some policies failed (`uju run`, `uju merge`, `uju retry`). |
| 130 | Stopped with Ctrl-C. |
