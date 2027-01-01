# 모델 문법

정의의 본문은 Python 의 일부분으로 씁니다. uju 는 본문을 실행하지 않고 읽어 C 로 옮기므로, C 에서 뜻이 분명한
꼴만 받습니다. 그 밖의 것은 빌드가 정의, 줄, 꼴, 이유를 적고 거절합니다. 몰래 Python 으로 대신 돌리는 일은
없습니다.

정의에서 부를 수 있는 함수는 [함수](functions.md)에 있습니다.

## 정의

| 꼴 | 뜻 |
| --- | --- |
| `@property` `def x(self) -> T:` | 시간에 따라 바뀌지 않는 값 |
| `def x(self, t: int) -> T:` | 달 `t` 마다의 값 |
| `@case(Product.X)`, `@case.default` | 한 상품의 정의, 또는 나머지 상품의 정의 |

다른 데코레이터와 다른 시그니처는 받지 않습니다. 반환 형식 `T` 는 꼭 적어야 하고 `int`, `float`, `bool`,
`str`, `Annotated[Array[T], Shape(...)]`, `Record` 하위 클래스 중 하나입니다. 본문 맨 위의 docstring 은
`uju inspect var` 와 ujuboard 가 보여 주는 설명입니다.

## 문장

| 문장 | 비고 |
| --- | --- |
| `x = expr`, `x: float = expr` | 지역 이름. 타입 표시는 읽지 않음 |
| `a[i, j] = expr`, `a[1:3] = expr`, `rec.field = expr`, `rec.field[i] = expr` | 이 정의에서 만든 배열이나 `return_value()` 로 얻은 Record 에 씀 |
| `x += expr`, `x *= expr`, ... | 아래 표의 연산자마다 있음 |
| `if` / `elif` / `else` | |
| `for i in range(...)` | 인자 1~3개, `else` 없음 |
| `while expr:` | `else` 없음 |
| `break`, `continue` | `continue` 는 루프의 본문이나 그 바로 안의 `if` 에 씀 |
| `return expr` / `return` | |
| `put(...)`, `lane_put(...)`, `carry_into(...)`, `self.grid_ref(...)` | 그 자체로 한 문장 |
| `try:` ... `except (ValueError, KeyError, IndexError, FileNotFoundError):` | 실패한 조회를 잡음 |
| `raise RuntimeError("...")`, `raise NotImplementedError("...")` | 그 메시지로 계약을 실패시킴. 실행의 실패 기록은 f-문자열의 식을 `{…}` 로 남김 |
| `with np.errstate(...):` | |
| `pass` | |

## 식

| 식 | 비고 |
| --- | --- |
| 숫자, 문자열, `True`, `False`, `None` | |
| 지역 이름과 `t` | |
| 모듈 상수: `sizes.X`, `enums.Product.X`, 그 모듈에서 가져온 이름 | 빌드 때 읽음 |
| `+ - * / // % **` | 배열끼리도 계산함. [조건 배열](functions.md#numpy)끼리의 `+` 와 `-` 는 받지 않음. `/` 는 부동소수점을 따름(0 으로 나누면 inf 나 NaN). `//` 와 `%` 는 내림. 정수를 0 으로 나누면 실행에서는 계약이 실패함([Python 경로에서는 0 이 나올 수 있음](../how-it-works.md#two-ways-to-compute)) |
| `a @ b` | 행렬곱 |
| `a & b`, <code>a &#124; b</code>, `a ^ b`, `~a` | `(x > 0.0) & ~done` 처럼 조건 배열을 합침. 앞의 셋은 정수에도 씀 |
| `-x`, `+x`, `not x`, `and`, `or` | |
| `a < b`, `a == b`, `a < b < c`, ... | |
| `a if cond else b` | |
| `a[i]`, `a[i, j]`, `a[i:]`, `a[::2]`, `a[...]`, `rec.field` | 음수 첨자는 끝에서부터 셈. 배열 밖의 첨자는 계약이 실패함 |
| `sum(expr for i in range(n) if cond)` | `min`, `max`, `any`, `all` 도 같음 |
| `np.array([expr for i in range(3)])`, `np.array([a, b])` | 리스트는 NumPy 함수의 인자로만 씀 |
| `f(x)`, `f(x, scale=2.0)` | 모델 패키지의 함수. [직접 쓴 함수](#functions-of-your-own) 참고 |
| `self.x`, `self.x(t)`, `self.x(t - 1)`, `self.x(k)` | 다른 정의 읽기 |
| `self.table_lookup(...)` 과 다른 입력 메서드 | [함수](functions.md#reading-inputs) 참고 |
| `self.scenario_id` 와 다른 실행 값 | [함수](functions.md#run-values) 참고 |
| f-문자열 | `raise` 메시지와 입력 읽기의 인자에서만 |
| `(a, b)` | 인자로만. 예: `np.zeros((a, b))` 의 모양 |

## 직접 쓴 함수 {#functions-of-your-own}

정의는 모델 패키지에 `def` 로 쓴 함수를 부를 수 있습니다. 인자를 받는 수식을 여러 정의가 함께 쓸 때 씁니다.

```python
def tiered_fee(amount: float, limit: float, low: float, high: float) -> float:
    """`amount` 가운데 `limit` 까지는 `high`, 나머지는 `low` 의 요율로 떼는 수수료입니다."""
    return high * min(amount, limit) + low * max(amount - limit, 0.0)


class Model(Uju):
    def expenses(self, t: int) -> float:
        return tiered_fee(self.account(t), 10_000.0, 0.005, 0.01) / 12.0
```

- 본문의 문법은 이 쪽과 같습니다. 인자와 모듈 상수만 읽습니다. `self` 를 읽거나 `return_value()` 와 `try` 를 쓸 수
  없습니다.
- 인자와 결과는 숫자, 문자, 배열입니다. 타입은 적지 않아도 됩니다. 매개변수의 기본값은 숫자나 문자이고, `*args` 와
  `**kwargs` 는 받지 않습니다.
- 모든 경로가 `return` 으로 끝나야 합니다. 자신을 다시 부를 수 없고, 데코레이터를 붙일 수 없습니다.
- 인자로 받은 배열은 고칠 수 없습니다. `y = np.copy(x)` 로 복사한 뒤에 고칩니다.

모델에 속한 값은 정의로 쓰는 편이 낫습니다. uju 가 그 값을 캐시하고, 그래프에 보여 주고, 결과로 저장할 수 있습니다.

## 시간 인덱스

시간 메서드는 다른 시간 메서드를 어느 정수 시점에서든 읽을 수 있습니다. 인덱스를 어떻게 쓰느냐가 계산 순서를
정합니다.

| 인덱스 | 읽는 곳 |
| --- | --- |
| `t` | 같은 달 |
| `t - k`, `t + k` | 정해진 달 수만큼 앞이나 뒤 |
| `k` (상수) | 정해진 한 달 |
| `12 * (t // 12 + 1)`, `max(t, 5)`, `t + 1` 을 담은 이름, `range(t + 1, n)` 을 도는 루프 변수 | uju 가 `인덱스 - t` 의 범위를 따져 방향을 찾음 |
| `self.duration(t) + 1` 처럼 실행 때에만 아는 값 | 허용. uju 는 앞일 수도 뒤일 수도 있다고 보고, 할 수 있으면 대상을 앞 층에서 계산하고, 아니면 실행 때 이미 계산된 값인지 확인함 |

시간 축 밖을 읽으면 그 계약이 `IndexError` 로 실패합니다. 모든 계약에서 밖을 읽는 경우는 `uju check` 가
보고합니다.

## 받지 않는 것

- lambda, 위의 꼴이 아닌 comprehension
- 값으로 쓰는 list, dict, set, tuple 과 모듈 수준 dict
- 다른 패키지의 함수. 대신 쓸 uju 함수가 있으면 빌드가 알려 줌
- `self` 를 다른 함수에 넘기기, 정의·입력 메서드·실행 값이 아닌 `self` 속성 읽기
- 정의 안의 `import` 나 `def`
- 문자열 인덱싱, 문자열 메서드, 문자열의 크기 비교
- Python 의 `round()` (`round_half_away` 와 그 형제 함수를 씀)
- 생성자로 Record 만들기(`return_value(MyRecord)` 를 씀)

## 왜 일부분만 받는가

받는 꼴마다 Python 과 같은 수를 계산하는 C 의 뜻이 하나씩 있습니다. 문법을 작게 두는 것이 엔진과 Python 경로가
같은 값을 낸다고 약속할 수 있는 까닭이고, 모델을 수식 목록처럼 읽히게 하는 까닭입니다.
