# uju changelog

## 0.41.0

uju now runs on macOS.

- **macOS, on Apple silicon and Intel.** `uju run` and `uju build` compile and run the engine on a Mac the same way as on Windows and Linux, and nothing else has to be installed. Every change to uju is now tested on both kinds of Mac.
- **The same values.** The results of the example models are compared between macOS, Windows and Linux on every change. They are the same except for the last digits of functions that come from the math library of the operating system.

Nothing changes in how you write or run a model on Windows and Linux. Engines are compiled again the first time you run a model after the upgrade.

```console
uv lock --upgrade-package uju
uv sync
```

Read more in the [installation guide](https://uju-project.github.io/uju/install/).

## 0.40.0

The first public release of uju, a framework for writing actuarial models in Python and running them as a compiled engine.

- **A model is a class.** Values that do not depend on time are properties, and values that do are methods of `t`. uju reads the source and works out which variables an output needs and in what order.
- **It runs as compiled code.** `uju run` compiles those definitions to a native engine, runs every policy and scenario, and writes the results as parquet files. The C compiler is installed with the package.
- **It is checked before it runs.** `uju check` reports duplicate definitions, missing inputs and definitions that cannot be ordered, without running anything.
- **Results can be traced and compared.** `uju inspect policy` computes one policy without a build and shows its values, its table lookups and the first error. `uju compare` compares the results of two runs.
- **Common formulas are included**: interest and annuities, mortality and survival, statistics and random numbers, dates, and linear algebra, along with about 70 NumPy functions.

uju needs Python 3.12 or later, on Windows or Linux with an x86-64 processor (AVX2). macOS and ARM are not supported yet. Until 1.0, a minor release can change names, options and file formats.

```console
uv add uju
```

Start with the [quickstart](https://uju-project.github.io/uju/quickstart/).
