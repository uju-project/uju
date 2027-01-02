# uju

uju is a framework for writing actuarial models in Python. A model is a class: values that do not
depend on time are properties, and values that do are methods of `t`. uju reads the source, works
out which variables an output needs and in what order, and compiles those definitions to a native
engine, so a model that reads like a specification runs at the speed of compiled code.

The documentation is at <https://uju-project.github.io/uju/>, in English and
[Korean](https://uju-project.github.io/uju/ko/).

This repository holds three packages.

| Package | What it is |
| --- | --- |
| [`uju`](apps/uju/README.md) | The framework and the `uju` command: check, build, run, compare. |
| [`ujuboard`](apps/ujuboard/README.md) | A dashboard for exploring a model's dependency graph and computed values in the browser. |
| [`ujucluster`](apps/ujucluster/README.md) | A job scheduler that spreads uju runs across Windows compute nodes. |

## Install

uju needs Python 3.12 or later, on Windows, Linux or macOS, with an x86-64 processor (AVX2) or,
on a Mac, Apple silicon. We recommend [uv](https://docs.astral.sh/uv/).

```console
uv add uju          # the framework and the uju command
uv add ujuboard     # the dashboard
uv add ujucluster   # the scheduler
```

## A first model

A model is a class with one small definition per variable.

```python
# mymodel/__init__.py
from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        return 100.0

    def reserve(self, t: int) -> float:
        if t == 0:
            return self.premium
        return self.reserve(t - 1) * 1.01 + self.premium
```

A model runs in a work folder: `uju.toml` holds the valuation date and says where the tables and the
policy data are and what to save. The [quickstart](https://uju-project.github.io/uju/quickstart/) goes
through a complete one, the example in this repository.

```console
cd examples/term-life
uv sync
uv run python make_data.py    # write the sample tables and policies
uv run uju check              # analyze the model without running it
uv run uju run                # build the engine, run every policy, write parquet
```

Two models that already run are in [`examples`](examples): [`term-life`](examples/term-life) projects
policies from tables, and [`worst-of-note`](examples/worst-of-note) values a structured note by
simulation. The website source is in [`site`](site), in English and Korean. Each package's README is
the full reference for that package.

## Status

uju is young. The engine and the command line are the most settled part; the scheduler is at an early
stage. Windows, Linux and macOS are tested for every change. ARM is supported on macOS only.

- Bug reports and questions are welcome in the issue tracker.
- We are not taking pull requests yet. If you want to change something, please open an issue first.

## License

[Apache License 2.0](LICENSE)
