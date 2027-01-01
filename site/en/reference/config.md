# Settings (`uju.toml`)

`uju.toml` is the one settings file people edit. It sits in the work folder, and every command finds it
by looking upward from the current folder (or takes it from `-C`). `uju init` and `uju config init` write
a commented one.

- **Precedence:** command-line options, then `uju.toml`, then the defaults in the code.
- **Paths** in the file are relative to the work folder. Write them in single quotes, `'C:\data'`:
  double quotes treat `\` as an escape and break Windows paths.
- **Encoding:** UTF-8 without a byte order mark. A file saved as UTF-16 or with a BOM is not read; uju
  says how to save it.
- **Unknown keys stop a run.** A misspelled key would otherwise be ignored and the default used, so
  `uju check`, `uju run` and `uju config check` report it as an error.
- `uju config show` prints every value in effect and whether it came from the file or the default.
- When the structure changes in a new version of uju, `uju config migrate` rewrites the file and keeps the
  values.
- `uju.toml` is per machine and per run, so it is not committed. What belongs to the model (products,
  the time axis, outputs) is in the [model contract](modelspec.md) instead.

## `[model]`

| Key | Meaning |
| --- | --- |
| `path` | The model folder to run, usually a version folder made by `uju publish` (`'\\server\models\1.2.0'`). Without it, the model package directly under the work folder. `--model` takes precedence. |

## `[build]`

| Key | Meaning |
| --- | --- |
| `dir` | The folder `uju build` and `uju index` write to. |
| `products` | The products to build, for a model that declares products. Required for such a model. `--products` takes precedence. |

## `[run]`

| Key | Meaning |
| --- | --- |
| `valuation_year`, `valuation_month` | The valuation date. Required. |
| `projection_months` | How many months to compute from the valuation date. Required. To reach maturity, at least `calc_end_max` of the model. |
| `table_dirs` | Folders to look for tables in, in order. An earlier folder wins. |
| `global_table_name` | The table `global_value` reads: a table name, not a path. Default `run_settings`. |
| `run_ids` | The run ids to compute. Each is a separate set of results. |
| `num_scenarios` | The number of scenarios. Part of the build: a new number builds once. Default 1. |
| `policy_dir` | The folder of policy parquet files. |
| `out_dir` | The root folder of results. |
| `group_by` | Policy columns to group `by_scenario` and `by_month` by. |
| `policies`, `scenarios` | The range of this run, `[start, stop)`. Usually given on the command line instead. |

### `[run.axes]`

Widths of the axes the model declares with `run_axis`. Each value builds once.

```toml
[run.axes]
NUM_FUNDS = 4
```

### `[run.params]`

Values of the parameters the model reads with `self.run_param`. Changing a value does not build again.

```toml
[run.params]
year_end_month = 6
```

## `[[run.vars]]`

What a run records. Repeat the block once per variable. Each names a time method and exactly one of
`time`, `times` or `range`.

```toml
[[run.vars]]
name = "reserve"
time = 0                                  # the valuation date

[[run.vars]]
name = "premiums"
times = [0, 3, 6, 9, 12]

[[run.vars]]
name = "claims"
range = { start = 0, end = 120, step = 12 }
```

`time = k` must be less than `projection_months`. `uju run --vars` replaces the list for one run.

## A complete example

```toml
[model]
path = '\\server\models\1.2.0'

[build]
products = ["term", "savings"]

[run]
valuation_year = 2026
valuation_month = 12
projection_months = 1200
table_dirs = ['data/scenarios', 'data/tables']
run_ids = [1, 2]
num_scenarios = 1000
policy_dir = 'data/policies'
out_dir = 'data/runs'
group_by = ['plan']

[run.params]
year_end_month = 12

[[run.vars]]
name = "reserve"
time = 0

[[run.vars]]
name = "net_cash_flow"
range = { start = 0, end = 1188, step = 12 }
```
