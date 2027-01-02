# Why uju

You write the calculation of one policy, the way you would write it on paper. uju turns it into a compiled
engine and runs it for every policy and every scenario.

## Fast, and still readable

| 10,000 whole life policies | Time |
| --- | ---: |
| The model in plain Python | 108 s |
| uju, one core | 5 s |
| uju, four cores | 2.3 s |

The usual way to make a Python model fast is to rewrite it: formulas become array operations, and the model
stops looking like the product. With uju the definitions stay as they are.
[Why it is fast](performance.md) explains what happens underneath.

## Change it and run it again

The first build of a product model takes a second or two, and a model that has not changed is not built again. You can
change an assumption, run the whole portfolio and look at the result before you lose your train of thought.

## No calculation order to maintain

```python
def in_force(self, t: int) -> float:
    if t == 0:
        return 1.0
    return self.in_force(t - 1) * (1.0 - self.qx_m)

def reserve(self, t: int) -> float:
    if t >= self.projection_months - 1:
        return self.net_cash_flow(t)
    return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

`in_force` reads the month before and `reserve` reads the month after. uju sees that in the source and computes one
forward and the other backward. You never write the loop, and a new variable never means reordering old ones.

## Mistakes come up before the run

`uju check` reads the model and its inputs without running anything. A missing column, a table key that does not
match, a name defined twice, a month outside the projection: you hear about them in seconds, not at the end of a long
run.

## Every number can be explained

`uju inspect policy` computes one policy step by step and shows each value and each table lookup behind it.
[ujuboard](ujuboard.md) shows the same in the browser, with the graph of what each variable reads.

## From a laptop to a cluster

`uju run --jobs` uses every core of one machine. [ujucluster](ujucluster.md) spreads the same run over many. The
model does not change, and a run split by policy gives the same value for every policy, to the last bit.

## Your formulas move over

If you already write models in Python, you will recognize most of a uju model. This is one formula in modelx and in uju.

=== "modelx"

    ```python
    def reserve(t):
        if t >= term_months:
            return 0.0
        return net_cash_flow(t) + reserve(t + 1) * discount_m
    ```

=== "uju"

    ```python
    def reserve(self, t: int) -> float:
        if t >= self.term_months:
            return 0.0
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
    ```

The [example models](https://github.com/uju-project/uju/tree/main/examples) include 22 products of the [lifelib](https://lifelib.io) library,
moved this way.
[Model grammar](reference/grammar.md) lists the Python you can use in a definition.

## How the speed was measured

The model is the [Korean whole life example](https://github.com/uju-project/uju/tree/main/examples/kr/whole-life) with its ten policies
repeated to 10,000, one scenario and up to 1,032 months. Both sides use the same definitions, add up the net cash flow
of each month over all policies, and ran on one core of an Intel Xeon at 2.30 GHz, on Linux with Python 3.12 and
uju 0.42.0.

- **Plain Python** is an ordinary class that remembers each value it has computed, so nothing is computed twice. The time
  is the median of three runs and leaves out startup.
- **uju** is the whole `uju run` command, startup and saving included. The time is the median of five runs, after
  the first build.

The total cash flows of the two agree to 11 digits. The ratio depends on the model, the number of policies and what is
saved. To time it on your machine, run this in the folder of the example:

```console
uv sync
uv run python compare_with_python.py
```
