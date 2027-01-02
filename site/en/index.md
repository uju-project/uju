---
title: Actuarial models in Python
hide:
  - navigation
  - toc
---

<div class="home-hero" markdown>
<div markdown>

# Write an actuarial model as a Python class. Run it as a compiled engine.

uju is a framework for actuarial projection models. You describe each variable once, as a property
or as a method of time. uju reads the source, works out which variables an output needs and in what
order, and compiles those definitions to native code in seconds.

[Get started](quickstart.md){ .md-button .md-button--primary }
[Install](install.md){ .md-button }
[GitHub](https://github.com/uju-project/uju){ .md-button }

</div>
<div markdown>

```python
class Model(Uju):
    @property
    def premium(self) -> float:
        return float(self.policy_field("premium", default=0.0))

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def reserve(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

</div>
</div>

<div class="home-speed" markdown>

## 20 times faster than the same model in plain Python

A Korean whole life product: 10,000 policies, projected by month to age 115.

<dl>
<dt>Python</dt><dd><span class="bar" style="--share: 1">108 s</span></dd>
<dt>uju</dt><dd><span class="bar uju" style="--share: 0.048">5 s</span></dd>
</dl>

The definitions are the same, and so are the results. [How it was measured](why-uju.md#how-the-speed-was-measured)

</div>

<figure class="home-board" markdown>
<img class="only-light" src="images/ujuboard-light.png" alt="ujuboard showing the dependency graph of a term life model and the reserve by month" width="1440" height="860">
<img class="only-dark" src="images/ujuboard-dark.png" alt="ujuboard showing the dependency graph of a term life model and the reserve by month" width="1440" height="860">
<figcaption markdown>The same model in [ujuboard](ujuboard.md): what each variable reads, and its values over time.</figcaption>
</figure>

## Why uju

<div class="home-why" markdown>

The model is the specification

:   A definition reads like the formula it implements. There is
    no separate calculation order to maintain: uju derives it from what each definition reads.

Only what you ask for is computed

:   Name the outputs, and uju follows the dependency graph
    back from them and leaves the rest out.

Compiled speed

:   Definitions are compiled to a native engine for each model, so a model that
    is easy to read is also fast to run over many policies and scenarios. [Why it is fast](performance.md)
    explains how.

Checked before it runs

:   `uju check` reports duplicate definitions, missing inputs and
    definitions that cannot be ordered, without running anything.

Plain files in, plain files out

:   Policies and tables are parquet files. Results are parquet
    files you can read with pandas.

</div>

## Run it in a minute

```console
git clone https://github.com/uju-project/uju uju
cd uju/examples/term-life
uv sync
uv run python make_data.py
uv run uju run
```

The [quickstart](quickstart.md) explains each step.

## The tools

| Tool | What it does |
| --- | --- |
| `uju` | The framework and the command line: check, build, run, compare. |
| [`ujuboard`](ujuboard.md) | A dashboard to explore a model's dependency graph and computed values in the browser. |
| [`ujucluster`](ujucluster.md) | A job scheduler that spreads runs across Windows compute nodes. |

## Where to go next

| If you want to | Read |
| --- | --- |
| run a model in a minute | [Quickstart](quickstart.md) |
| see what uju gives you | [Why uju](why-uju.md) |
| write your own model | [Writing a model](guide/model.md), [Tables and inputs](guide/inputs.md) |
| know what a definition can call | [Functions](reference/functions.md), [Model grammar](reference/grammar.md) |
| understand what uju does with the class | [How uju works](how-it-works.md), [Why it is fast](performance.md) |
| run at scale | [Running and results](guide/running.md), [ujucluster](ujucluster.md) |

uju is open source under the Apache License 2.0.
