# uju

Write an actuarial model as a Python class. Run it as a compiled engine.

A model is a class with one small definition per variable: values that do not depend on time are
properties, and values that do are methods of `t`. uju reads the source, works out which variables an
output needs and in what order, and compiles those definitions to native code.

```python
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

## Install

uju needs Python 3.12 or later, on Windows, Linux or macOS, with an x86-64 processor (AVX2) or, on a Mac,
Apple silicon. The C compiler comes
with it as a Python package.

```console
uv add uju            # or: pip install uju
uvx uju init my-model # start a new project
```

`uju check` analyzes a model without running it, and `uju run` builds the engine, runs every policy and
writes parquet files. The [quickstart](https://uju-project.github.io/uju/quickstart/) runs a complete
example in about a minute.

## Links

- [Website and guide](https://uju-project.github.io/uju/), also in [Korean](https://uju-project.github.io/uju/ko/)
- [Full reference](https://github.com/uju-project/uju/blob/main/apps/uju/README.md)
- [Changes](https://github.com/uju-project/uju/blob/main/apps/uju/CHANGELOG.md)
- [Source and issues](https://github.com/uju-project/uju)

Related packages: [ujuboard](https://pypi.org/project/ujuboard/), a dashboard for exploring a model, and
[ujucluster](https://pypi.org/project/ujucluster/), a scheduler for Windows compute nodes.
