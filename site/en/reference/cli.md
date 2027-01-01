# Commands

`uju --help` and `uju <command> --help` print the same information with every option. This page is the
overview.

## Options for every command

| Option | Meaning |
| --- | --- |
| `-C DIR`, `--directory DIR` | the work folder, the folder that holds `uju.toml`. Without it, uju looks upward from the current folder. |
| `--model DIR` | the model folder: the folder with the model package directly under it. Without it, `[model] path` of `uju.toml`, or else the work folder. |
| `-q`, `--quiet` | only the closing `[done]` line, warnings and errors |
| `-v`, `--verbose` | also the lines that are normally left out |

These options work before or after the command: `uju -C runs/2026-12 run` is `uju run -C runs/2026-12`.
Relative paths in `uju.toml` are relative to the work folder; relative paths on the command line are
relative to the current folder.

Output lines start with a tag: `[ok]`, `[info]`, `[skip]`, `[warning]`, `[error]`, `[failed]`, `[done]`.
Commands with `--json` write one JSON document to stdout for scripts; the exit code is the same.

## Projects and settings

| Command | What it does |
| --- | --- |
| `uju init [DIR]` | Creates a model project: package, `uju.toml`, `pyproject.toml`, `CHANGELOG.md`, data folders. Runs without an installation as `uvx uju init my-model`. |
| `uju config init` | Writes a commented `uju.toml`. |
| `uju config show [--json]` | Prints the settings in effect and where each value comes from. |
| `uju config check` | Checks `uju.toml` against the known settings; misspelled keys are errors. |
| `uju config migrate` | Rewrites `uju.toml` in the current structure, keeping every value. |
| `uju format [--check]` | Sorts the definitions of mixins and the entries of `records.py`, `enums.py`, `sizes.py`. |

## Checking and looking inside

| Command | What it does |
| --- | --- |
| `uju check [--json]` | Checks the settings and the model without running. Exit code 1 on any error. |
| `uju inspect var NAME` | One variable: where it is defined, its form and direction, what it reads, what reads it. |
| `uju inspect policy N[,N] [--times A:B[:S]] [--scenario S] [--run-id R]` | Computes policies on the Python path and prints values, lookups and the first exception. |
| `uju doctor [--json]` | Checks this machine: Python, uju, compiler, cache folder, memory, disk. Needs no project. |

## Building and running

| Command | What it does |
| --- | --- |
| `uju run` | Computes and writes results. Builds on a cache miss. |
| `uju build [DIR] [--products P] [--vars V]` | Builds the engine into a folder you can inspect or move. |
| `uju index [DIR]` | Writes only the dependency graph and metadata of a build folder. Fast; no compiling. |
| `uju retry OUT_DIR [--out DIR]` | Computes only the failed policies of a result folder again and repairs it. |
| `uju merge OUT_DIR... --out DIR` | Merges the results of a split run. Stops on gaps, overlaps or mixed inputs. |
| `uju compare A B [--rtol R] [--atol A]` | Compares two result folders. Exit code 1 if they differ. |
| `uju export OUT_DIR --out FILE` | Writes results as one Excel workbook (`.xlsx`) or CSV files (`.csv`). |

Options of `uju run`:

| Option | Meaning |
| --- | --- |
| `--vars NAME[,NAME]` | what to record, instead of `[[run.vars]]`: `NAME`, `NAME(N)` or `NAME(start:end:step)` |
| `--policies A:B`, `--scenarios A:B` | the range of this run, 0-based and half-open |
| `--out DIR` | the result folder, instead of `[run] out_dir` |
| `-j [N]`, `--jobs [N]` | workers on this machine; without `N`, as many as cores and memory allow |
| `--chunk-size N` | policies per shard with `-j` |
| `--keep-parts` | keep the shard folders after merging |
| `--build-dir DIR` | run a folder made by `uju build` as it is |
| `--no-build` | stop instead of building on a cache miss |
| `--cache-dir DIR` | the cache root, instead of `UJU_CACHE_DIR` or the user cache |

## Data

| Command | What it does |
| --- | --- |
| `uju data convert FILE --out DIR [--keys K1,K2]` | Converts CSV or Excel to parquet; `--keys` become the index. |
| `uju data show PATH [--json]` | Prints keys, columns, types, row count and duplicate keys of parquet files. |

## Models and caches

| Command | What it does |
| --- | --- |
| `uju publish --out ROOT [--check]` | Puts the model package into `ROOT/<version>/` with release notes and file hashes. Never overwrites. |
| `uju cache show` | Shows the cache root, where it came from, and the build entries and table pools. |
| `uju cache prune`, `uju cache clean` | Removes old or all cache entries. |
| `uju cache dir` | Prints only the path of the cache root, for scripts. |

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | done |
| 1 | an error, or outputs that differ (`compare`) |
| 2 | a usage error |
| 3 | done, but some policies failed |
| 130 | stopped with Ctrl-C |

## Environment

uju has one environment variable of its own, `UJU_CACHE_DIR`, the cache root. Everything that changes a result
comes from `uju.toml` and the command line, never from the environment, so a variable left on one
machine cannot change its numbers. `.env` files are not read.
