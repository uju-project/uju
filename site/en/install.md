# Install

uju needs **Python 3.12 or later** and runs on Windows, Linux and macOS. We recommend
[uv](https://docs.astral.sh/uv/) to manage Python and packages.

## In a project

```console
uv add uju
```

This installs the framework and the `uju` command. The C compiler uju uses to build the engine
comes with it as a Python package, so there is nothing else to install.

The other two tools are separate packages. Add the ones you need.

```console
uv add ujuboard      # dashboard
uv add ujucluster    # job scheduler
```

## Supported systems

| | Windows | Linux | macOS |
| :--- | :--- | :--- | :--- |
| `uju`, `ujuboard` | tested | tested | tested |
| `ujucluster` coordinator and command line | tested | tested | tested |
| `ujucluster` compute node | Windows only, early stage | not supported | not supported |

"Tested" means the whole test suite runs on that system for every change.

- uju compiles its engine for x86-64 processors with AVX2, which most Intel and AMD processors made
  since about 2015 have, and on macOS 13 or later also for Apple silicon. With an ARM build of Python on
  Windows or Linux, `uju build` and `uju run` stop with an error, and `uju doctor` reports it.
  Use an Apple silicon build of Python on a Mac that has it: an Intel one runs the engine only on macOS 15 or later.
- A ujucluster compute node logs on as the person who submitted the job and keeps its key in the
  Windows key store, so nodes run on Windows only. Parts of the node's Windows-only code have not
  been verified on real nodes yet; see [ujucluster](ujucluster.md).

## Check the machine

```console
uv run uju doctor
```

`uju doctor` reports whether this machine is ready to build and run models. It needs no settings
file and no model.

## Start a new model

```console
uvx uju init my-model
cd my-model
uv sync
```

`uju init` creates a project with the standard layout: a model package, a settings file
(`uju.toml`) and folders for tables, scenarios and policies. To see a model that already runs,
follow the [quickstart](quickstart.md).
