# Model grammar

A definition body is written in a subset of Python. uju reads it without running it and translates it to
C, so only forms with a clear meaning in C are accepted. The build refuses anything else and prints the
definition, the line, the form and the reason. There is no silent fallback to Python.

The functions a definition can call are in [Functions](functions.md).

## Definitions

| Form | Meaning |
| --- | --- |
| `@property` `def x(self) -> T:` | a value that does not depend on time |
| `def x(self, t: int) -> T:` | a value for each month `t` |
| `@case(Product.X)`, `@case.default` | a definition for one product, or for the others |

No other decorators, no other signatures. The return type `T` is required and is one of `int`, `float`,
`bool`, `str`, `Annotated[Array[T], Shape(...)]` or a `Record` subclass. A docstring at the top of the body
is the description that `uju inspect var` and ujuboard show.

## Statements

| Statement | Notes |
| --- | --- |
| `x = expr`, `x: float = expr` | a local name; the annotation is not used |
| `a[i, j] = expr`, `a[1:3] = expr`, `rec.field = expr`, `rec.field[i] = expr` | writes into an array made in this definition or a Record from `return_value()` |
| `x += expr`, `x *= expr`, ... | with every operator of the table below |
| `if` / `elif` / `else` | |
| `for i in range(...)` | 1 to 3 arguments, no `else` |
| `while expr:` | no `else` |
| `break`, `continue` | `continue` stands in the body of the loop or in an `if` directly in it |
| `return expr` / `return` | |
| `put(...)`, `lane_put(...)`, `carry_into(...)`, `self.grid_ref(...)` | as statements of their own |
| `try:` ... `except (ValueError, KeyError, IndexError, FileNotFoundError):` | catches a failed lookup |
| `raise RuntimeError("...")`, `raise NotImplementedError("...")` | fails the policy with that message; the failure record of a run shows an expression of an f-string as `{…}` |
| `with np.errstate(...):` | |
| `pass` | |

## Expressions

| Expression | Notes |
| --- | --- |
| numbers, strings, `True`, `False`, `None` | |
| local names and `t` | |
| module constants: `sizes.X`, `enums.Product.X`, names imported from those modules | read at build time |
| `+ - * / // % **` | also between arrays, except `+` and `-` between [arrays of conditions](functions.md#numpy). `/` follows floating point (division by zero is inf or NaN); `//` and `%` floor; integer division by zero fails the policy in a run ([on the Python path it can give 0](../how-it-works.md#two-ways-to-compute)) |
| `a @ b` | matrix product |
| `a & b`, <code>a &#124; b</code>, `a ^ b`, `~a` | combine arrays of conditions, as in `(x > 0.0) & ~done`; the first three also take integers |
| `-x`, `+x`, `not x`, `and`, `or` | |
| `a < b`, `a == b`, `a < b < c`, ... | |
| `a if cond else b` | |
| `a[i]`, `a[i, j]`, `a[i:]`, `a[::2]`, `a[...]`, `rec.field` | a negative index counts from the end, and an index outside the array fails the policy |
| `sum(expr for i in range(n) if cond)` | also `min`, `max`, `any` and `all` |
| `np.array([expr for i in range(3)])`, `np.array([a, b])` | a list only as an argument of a NumPy function |
| `f(x)`, `f(x, scale=2.0)` | a function of the model package, see [Functions of your own](#functions-of-your-own) |
| `self.x`, `self.x(t)`, `self.x(t - 1)`, `self.x(k)` | reads of other definitions |
| `self.table_lookup(...)` and the other input methods | see [Functions](functions.md#reading-inputs) |
| `self.scenario_id` and the other run values | see [Functions](functions.md#run-values) |
| f-strings | only in a `raise` message and as an argument of an input read |
| `(a, b)` | only as an argument, such as the shape in `np.zeros((a, b))` |

## Functions of your own

A definition can call a function written with `def` in the model package. Use one when several definitions
share a formula that takes arguments.

```python
def tiered_fee(amount: float, limit: float, low: float, high: float) -> float:
    """Charges `high` on the part of `amount` up to `limit` and `low` on the rest."""
    return high * min(amount, limit) + low * max(amount - limit, 0.0)


class Model(Uju):
    def expenses(self, t: int) -> float:
        return tiered_fee(self.account(t), 10_000.0, 0.005, 0.01) / 12.0
```

- The body has the grammar of this page. It reads its arguments and module constants. It cannot read `self`,
  use `return_value()` or contain `try`.
- Arguments and results are numbers, text or arrays. Annotations are optional. Parameters may have a number
  or text as default, and `*args` and `**kwargs` are not accepted.
- Every path must end with `return`, a function cannot call itself, and it has no decorator.
- A function cannot change an array it was given. Copy it first: `y = np.copy(x)`.

A value that belongs to the model is better as a definition: uju caches it, shows it in the graph and can save it.

## Time indexes

A time method may read another time method at any integer time. How the index is written decides the
order of computation.

| Index | Read |
| --- | --- |
| `t` | the same month |
| `t - k`, `t + k` | a fixed number of months back or ahead |
| `k` (a constant) | one fixed month |
| `12 * (t // 12 + 1)`, `max(t, 5)`, a name bound to `t + 1`, a loop variable over `range(t + 1, n)` | uju works out the range of `index - t` to find the direction |
| `self.duration(t) + 1` and other values only known at run time | allowed; uju treats it as possibly ahead or behind, computes the target in an earlier layer where it can, and otherwise checks at run time that the value is already computed |

Reading outside the time axis fails that policy with an `IndexError`. `uju check` reports reads that are
outside for every policy.

## Not accepted

- lambdas, and comprehensions other than the forms above
- lists, dicts, sets and tuples as values, and module-level dicts
- functions of other packages; the build names the uju function to use where there is one
- passing `self` to another function, or reading `self` attributes other than definitions, input
  methods and run values
- `import` or `def` inside a definition
- string indexing, string methods and ordering comparisons of strings
- Python's `round()` (use `round_half_away` and its siblings)
- creating a Record with its constructor (use `return_value(MyRecord)`)

## Why a subset

Each accepted form has one meaning in C that gives the same number as Python. Keeping the grammar small
is what lets uju promise that the engine and the Python path agree, and it keeps a model readable as a
list of formulas.
