# uju changelog

## 0.42.0

Many models run faster, and nothing in a model has to change. All 24 example models give exactly the same results as with 0.41.0.

- **Saving many months for each policy.** Writing the results no longer takes longer than computing them. The [whole life example](https://github.com/uju-project/uju/tree/main/examples/kr/whole-life), repeated to 10,000 policies with the net cash flow of every month saved for each policy, runs about ten times as fast. Runs that save only a few months gain nothing from this change.
- **Functions called from properties.** When a property calls a function you wrote with `def`, or one from `uju.finance`, uju now computes it as compiled code. Before, Python computed that property and every property that reads it, for each policy. With 3,000 policies, whole runs of the US term life and universal life examples are about twice as fast. Properties that call a function returning an array are still computed by Python.
- **Policy fields without a default.** A field declared without a default, such as `policy_field(str)`, and the properties that read it are now compiled as well. With 3,000 policies, a whole run of the Korean cancer insurance example is more than three times as fast. A policy that lacks the field still fails with the same message.

There are also 22 new example models of insurance products in [Korea](https://github.com/uju-project/uju/tree/main/examples/kr) and the [United States](https://github.com/uju-project/uju/tree/main/examples/us), moved from the lifelib library.

Engines are compiled again the first time you run a model after the upgrade.

```console
uv lock --upgrade-package uju
uv sync
```

Read more in [Why it is fast](https://uju-project.github.io/uju/performance/).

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
