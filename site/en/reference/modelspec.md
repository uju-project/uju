# The model contract

A model tells the framework about itself in one place: `uju_spec`, a `ModelSpec` assigned in the model
class. Everything here is a fact of the model, so it lives in the model source, which is versioned and
published with the model, and not in `uju.toml`, which differs from machine to machine.

```python
from uju import ModelSpec, Uju

from . import sizes


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=("reserve", "net_cash_flow", "claims"),
        calc_origin="months_since_issue",
        calc_end="term_months",
        calc_end_max=12 * sizes.MAX_TERM_YEARS,
        optional_policy_fields=("rider_rate",),
    )
```

`ModelSpec` takes keyword arguments only and checks them when the model is imported, so a wrong entry
stops at once with the name of the field.

| Field | Default | Meaning |
| --- | --- | --- |
| `outputs` | `()` | Time methods a run can record. One build computes all of them, so choosing among them in `[[run.vars]]` does not compile again. Without it, the build computes only what the run records. |
| `calc_origin` | `""` | Where the valuation date is on the model's time axis. Empty means the axis starts at the valuation date. |
| `calc_end` | `""` | Where the computation of a policy ends (exclusive). Empty means the end of the time axis. |
| `calc_end_max` | `None` | The length of the time axis: an upper bound no policy exceeds. Without it the length is `[run] projection_months`. |
| `products` | `()` | The products, as an enum class or a collection of values. `@case` selects definitions by them, and `[build] products` chooses among them. |
| `product_files` | `{}` | Policy file name (without extension, any case) to the product of that file. |
| `optional_policy_fields` | `()` | Policy fields the data may not have by design. A missing one is reported as information instead of a warning. |
| `carry_across_policies` | `()` | Attributes whose value the Python calculation keeps from the previous policy while the fields it depends on are the same. The engine does not use it. |
| `run_column` | `"run_{id}"` | The column of the global table that `global_value` reads, with `{id}` where the run id goes. |

## The computation range

Many models start their time axis at policy issue, not at the valuation date. Then `calc_origin` names the
property that holds the valuation date on that axis.

```python
    @property
    def months_since_issue(self) -> int:
        return (self.valuation_year - self.inception_year) * 12 + self.valuation_month - self.inception_month

    @property
    def term_months(self) -> int:
        return self.term_years * 12
```

- `calc_origin` and `calc_end` are written as `name`, `name + k`, `name - k` or an integer `k`, where
  `name` is a `@property` of the model that exists for every product.
- Results are always relative to the valuation date: `time = 0` in `[[run.vars]]` and row 0 of
  `by_month` are the valuation date for every policy, so policies with different durations add up as
  they are.
- The months before the valuation date are still computed, because values such as an account balance
  are built up from issue. `calc_end` cuts what comes after the end of a policy: from there on the values
  are 0 whatever the formulas give. In a model that is already 0 after the end, it saves work without
  changing any value.
- `calc_end_max` must be set for an axis that starts at issue. Otherwise the axis has only
  `projection_months` months and long policies are cut before maturity.
- A policy whose valuation date is at or after its `calc_end`, such as one that matures in the valuation
  month or matured before it, has no month left to compute. All of its values are 0 and it is not a
  failed policy. A negative `calc_origin` (a policy issued after the valuation date) is read as 0.

The build log prints the range it read, so you can check that the valuation date is where you meant.

## Carrying values across policies

```python
    uju_spec = ModelSpec(carry_across_policies=("premium_rates",))
```

`premium_rates` is then computed again only when a policy field it depends on changes from the previous
policy. uju finds those fields from the dependency graph, so you name only the attribute. Sorting policies
by those fields makes the reuse more frequent.

This applies where Python computes the model, as `uju inspect` and ujuboard do. The engine that `uju run`
uses computes every policy again, so the setting changes neither the speed nor the values of a run.
