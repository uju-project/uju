# 함수

정의에서 부를 수 있는 모든 것입니다. 정의는 C 로 컴파일되므로 이 쪽의 함수와 모델 패키지에 `def` 로 쓴 함수만 부를
수 있고, 그 밖의 것은 빌드가 줄과 이유를 적고 거절합니다. 정의에 쓸 수 있는 꼴(문장, 연산자, 루프)은
[모델 문법](grammar.md)에, 함께 쓰는 예는 [수식, 배열, 시뮬레이션](../guide/math.md)에 있습니다.

함수는 이렇게 나뉩니다.

- [입력 읽기](#reading-inputs): 계약, 표, 실행 설정을 읽는 `self` 의 메서드
- [실행 값](#run-values): `self.scenario_id`, `self.valuation_year` 같은 실행의 값
- [uju 도우미](#uju-helpers): `uju` 에서 가져오는 배열·반올림·문자 함수
- [Python 내장 함수와 모듈](#python-built-ins-and-modules): `int`, `sum`, `math.exp` 등
- [NumPy](#numpy): 배열 전체의 연산, `np.sum`, `np.where`, `np.interp` 등
- [uju 라이브러리](#the-uju-library): 이자, 생명 확률, 확률 분포, 난수, 날짜, 행렬
- [오류](#errors): 실패한 조회를 잡고 계약을 실패로 남기기
- [선언](#declarations): 모델이 클래스나 모듈 수준에 쓰는 것(`policy_field`, `lane_axis`, `run_axis`, `case`,
  `ModelSpec`, `Record`)

함수가 어디서 실행되는지가 속도를 좌우합니다. 입력 읽기, 문자 함수, `calendar.monthrange` 는 엔진 전에 계약마다 한 번
실행되고, 나머지는 엔진 안에서 실행됩니다. [빠른 이유](../performance.md)를 참고하세요.

## 입력 읽기 {#reading-inputs}

모두 `self` 에서 부릅니다. 아무것도 찾지 못한 읽기는 `default=` 를 주지 않은 한, 무엇이 없는지 적은 오류로 그
계약을 중단합니다.

### 계약 칸

| 메서드 | 반환 |
| --- | --- |
| `self.policy_field(name, default=...)` | 지금 계약의 칸 하나 |

숫자는 실수로, 문자는 대문자로 반환합니다. `default=float("nan")` 은 기본값이 없는 것으로 봅니다. 보통은 클래스
수준에서 [`policy_field`](#policy_field) 로 선언합니다.

```python
    @property
    def rider_rate(self) -> float:
        return self.policy_field("rider_rate", default=0.0)
```

### 표

| 메서드 | 반환 |
| --- | --- |
| `self.table_lookup(table, *keys, default=...)` | 그 키의 숫자. 인자 하나를 더 주면 그것이 값 컬럼 이름입니다 |
| `self.table_lookup_text(table, *keys, default=...)` | 같은 것을 문자로 |
| `self.table_cell(table, row, column, default=...)` | 1부터 센 행의 숫자. 0 은 마지막 행, 음수는 마지막 행에서 거꾸로 |
| `self.table_cell_text(table, row, column, default=...)` | 같은 것을 문자로 |
| `self.table_row_count(table)` | 행 수 |
| `self.table_column_count(table)` | 값 컬럼 수(키는 세지 않음) |

```python
qx = self.table_lookup("mortality", self.issue_age, "qx")
first = self.table_lookup("rates", self.plan)                      # 첫 값 컬럼
label = self.table_lookup_text("plans", self.plan, "label", default="")
last = self.table_cell("curve", self.table_row_count("curve"), "rate")
```

표 이름, 키, 컬럼은 대소문자를 가리지 않습니다. 빈 칸은 0 으로 읽습니다. 같은 키가 여럿이면 첫 행을 읽습니다.
문자는 계약 필드의 문자처럼 대문자로 반환합니다.
표의 모양은 [표와 입력](../guide/inputs.md#tables)에 있습니다.

### 실행 설정

| 메서드 | 반환 |
| --- | --- |
| `self.global_value(name, default=...)` | 전역 표에서 이번 실행의 설정 하나 |
| `self.run_param(name, default)` | `[run.params]` 의 `name` 값, 없으면 `default` |

```python
expense_rate = self.global_value("expense_rate", default=0.0)
year_end_month = self.run_param("year_end_month", 12)
```

- `global_value` 는 표 `run_settings`(또는 `[run] global_table_name`)를 읽습니다. 설정마다 한 행, 실행마다 한
  컬럼이고 컬럼 이름은 기본이 `run_{id}` 입니다. 기본값의 자료형이 값의 자료형을 정합니다.
- `run_param` 은 매개변수의 선언이기도 하므로 이름과 기본값을 리터럴로 씁니다. 기본값이 자료형을 정합니다. 정수
  매개변수는 `6.5` 를 거절합니다.

### 시나리오 표

| 메서드 | 반환 |
| --- | --- |
| `self.grid_ref(out, table, *keys)` | `out`(정수 다섯 개)에 `table` 의 `keys` 행을 가리키는 참조를 채워 반환 |
| `self.grid_cell(ref, scenario, month, default=...)` | 참조한 행에서 그 시나리오와 달의 값 |
| `self.scenario_column(table, *keys, year, month)` | 한 달의 모든 시나리오 값을 시나리오 축 배열로 |
| `self.scenario_column_date(table, *keys, yyyymm)` | 같은 것을 달은 `YYYYMM` 숫자 하나로 |

`grid_cell` 의 `month` 는 `연도 * 12 + 월` 입니다. `scenario` 는 `self.scenario_id` 처럼 0부터 세는 번호이고, 표의
시나리오 레벨에 적힌 값이 아닙니다. 표의 시나리오 수를 벗어난 번호는 `default` 가 있어도 그 계약을
멈춥니다(`IndexError`). 참조는 반환 타입이 `Annotated[Array[int], Shape(5)]` 인 프로퍼티에 두어 계약마다 한 번
만듭니다. 참조는 `grid_ref` 만 채웁니다. 참조의 정수는 실행이 읽는 표 안의 위치라서, 손으로 적은 참조는 다른 칸을
읽습니다.

```python
    @property
    def rate_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "short_rates", "usd")
        return out

    def short_rate(self, t: int) -> float:
        month = self.valuation_year * 12 + self.valuation_month + t
        return self.grid_cell(self.rate_ref, self.scenario_id, month)
```

`grid_ref` 자체는 실패하지 않습니다. 표나 행이 없으면 읽을 때 실패하는 참조를 만듭니다. 표 밖의 달은 빠진
값입니다(`default=` 가 적용됩니다). `scenario_column` 은 표 밖에서 NaN 을 반환합니다. 표의 모양은
[시나리오 표](../guide/inputs.md#scenario-tables)에 있습니다.

## 실행 값 {#run-values}

`self` 의 속성으로 읽습니다. 위의 메서드 말고 정의가 읽을 수 있는 `Uju` 속성은 이것뿐입니다.

| 속성 | 값 |
| --- | --- |
| `self.projection_months` | 평가 시점부터의 프로젝션 지평(개월) |
| `self.valuation_year` | 평가 시점의 연도 |
| `self.valuation_month` | 평가 시점의 월(1~12) |
| `self.run_id` | 계산 중인 실행 번호 |
| `self.policy_id` | 계약 파일 안에서 계약의 행 번호(0부터) |
| `self.policy_file_stem` | 확장자를 뗀 계약 파일 이름(대문자) |
| `self.scenario_id` | 계산 중인 시나리오(0부터) |

`self.scenario_id` 를 직접 또는 다른 정의를 거쳐 읽으면 그 정의는 시나리오에 따라 달라지는 정의가 됩니다.

## uju 도우미 {#uju-helpers}

`uju` 에서 가져와 `self` 없이 부릅니다.

```python
from uju import at, put, round_half_away, text_left
```

결과가 인자만으로 정해집니다. Python 경로는 Python 함수를 부르고, 엔진은 같은 뜻의 C 코드를 실행합니다.

### 배열

| 함수 | 하는 일 |
| --- | --- |
| `at(array, i, ...)` | 원소를 읽습니다. 어느 축이든 배열 밖이면 0(문자면 `""`) |
| `put(array, i, ..., value)` | 원소를 씁니다. 배열 밖 쓰기는 버립니다 |
| `text_array(*shape)` | 빈 문자열로 채운 지역 문자 배열 |
| `text_at(array, i, ...)` | 문자 원소를 읽습니다. 배열 밖이면 `""` |
| `lane_at(array, i, ...)` | 첫 축이 시나리오 축인 배열의 `array[:, i, ...]` 를 시나리오 벡터로. 밖이면 0 벡터 |
| `lane_put(array, i, ..., value)` | `array[:, i, ...] = value`. 밖이면 버리고, 스칼라는 모든 시나리오에 씁니다 |
| `carry_into(record, previous)` | 앞 시점 Record 의 칸을 이번 시점 Record 에 복사합니다 |

`at` 과 `put` 은 짝입니다. 배열 끝을 넘는 첨자 계산(`at(rates, k + 1)`)에 따로 경계 검사가 필요 없고, 밖에
떨어지는 쓰기는 일어나지 않습니다.

음수 첨자는 Python 처럼 뒤에서 셉니다. 길이가 `n` 인 축에서 `-1` 부터 `-n` 까지는 배열 안이고, `n` 이상과
`-n` 미만만 밖입니다. 그래서 `at(rates, k - 1)` 은 `k` 가 0 일 때 마지막 원소를 읽습니다. 첫 원소 앞을 0 으로
보려면 검사를 적습니다: `at(rates, k - 1) if k > 0 else 0.0`. `text_at`, `lane_at`, `lane_put` 도 같은
규칙입니다.

```python
    def account(self, t: int) -> records.Account:
        rec = return_value(records.Account)
        if t > 0:
            carry_into(rec, self.account(t - 1))
        rec.value = rec.value * (1.0 + self.monthly_rate(t)) + self.premium
        return rec
```

### 반환 저장소

| 함수 | 하는 일 |
| --- | --- |
| `return_value()` | 0 으로 채운 배열 반환의 저장소 |
| `return_value(MyRecord)` | 0 으로 채운 Record 반환의 저장소 |

정의마다 한 번, 반환 타입에 맞는 꼴로 부릅니다. 엔진에서는 출력 칸 그 자체라 복사가 없습니다.

### 반올림과 정수

| 함수 | 하는 일 | 예 |
| --- | --- | --- |
| `round_half_away(x, d)` | 소수 `d` 자리로 반올림. 절반은 0 에서 먼 쪽으로 | `round_half_away(2.5, 0)` 은 `3.0` |
| `round_away(x, d)` | 0 에서 먼 쪽으로 올림 | `round_away(31.0, -1)` 은 `40.0` |
| `round_toward_zero(x, d)` | 0 쪽으로 버림 | `round_toward_zero(39.0, -1)` 은 `30.0` |
| `exact_int(x)` | `int` 로 바꿉니다. 소수, NaN, 무한대면 그 계약이 실패합니다 | `exact_int(88.0)` 은 `88` |

Python 의 `round()` 는 절반을 짝수 쪽으로 반올림하고, 허용하지 않습니다. `round_half_away` 를 씁니다. 음수 `d`
는 소수점 위에서 반올림합니다. `int(88.5)` 는 조용히 88 이 되지만, `exact_int` 는 기간이나 건수의 소수를 대개 그런
것처럼 데이터 오류로 봅니다.

### 문자

| 함수 | 하는 일 |
| --- | --- |
| `text_left(s, n)` | 앞 `n` 글자 |
| `text_right(s, n)` | 뒤 `n` 글자(`n` 이 0 이면 `""`) |
| `text_mid(s, offset, length)` | `offset`(0부터)에서 `length` 글자 |
| `text_length(s)` | 글자 수 |
| `num_to_text(x, d)` | 소수 `d` 자리의 문자로 바꾼 숫자. Python 의 `f"{x:.2f}"` 와 같은 표기라 `num_to_text(2.5, 0)` 은 `"2"` |
| `text_to_num(s)` | 문자를 숫자로. 숫자가 아니면 실패합니다 |

```python
    @property
    def region(self) -> str:
        return text_left(self.plan, 2)

    @property
    def is_domestic(self) -> bool:
        return self.region == "KR"
```

엔진에서 문자는 정수 코드이고 `==` 와 `!=` 로만 비교할 수 있습니다. 문자 함수와 `+` 이어 붙이기는 엔진 전에
계약마다 한 번 실행되고, 결과를 코드로 넘깁니다. 문자의 크기 비교, 첨자, 문자열 메서드는 허용하지 않습니다.

## Python 내장 함수와 모듈 {#python-built-ins-and-modules}

| 이름 | 참고 |
| --- | --- |
| `int(x)`, `float(x)` | 변환. NaN 이나 무한대의 `int` 는 그 계약이 실패합니다 |
| `min(a, b, ...)`, `max(a, b, ...)` | 결과는 인자 가운데 넓은 쪽의 자료형입니다 |
| `abs(x)` | |
| `len(array)` | 첫 축의 길이 |
| `range(...)` | 인자 1~3개. `for` 루프와 아래의 꼴에 씁니다 |
| `sum(value for i in range(...))` | `min`, `max`, `any`, `all` 도 같습니다. 끝에 `if 조건` 을 붙일 수 있습니다 |
| `calendar.monthrange(year, month)[0]`, `[1]` | 그달 첫날의 요일(`[0]`)과 그달의 날 수(`[1]`). 상수 첨자를 호출 바로 뒤에 붙여 씁니다. 입력 읽기처럼 엔진 전에 계산하므로 프로퍼티나 기록하지 않는 시간 메서드에서 부릅니다. 날 수는 [`days_in_month`](#uju-dates) 가 엔진 안에서 계산합니다 |

```python
    @property
    def total_premium(self) -> float:
        return sum(self.premium_due(t) for t in range(self.projection_months))

    @property
    def last_rider_month(self) -> int:
        return max(t for t in range(self.projection_months) if self.rider_payment(t) > 0.0)
```

`min` 과 `max` 에 모을 값이 하나도 없으면 그 계약이 실패합니다. `max((x for ...), default=0)` 처럼 `default=` 를 주면
그 값을 냅니다. `any` 와 `all` 은 결과가 정해지는 원소에서 멈춥니다.

### `math`

| 함수 | |
| --- | --- |
| `sqrt`, `exp`, `expm1`, `log`, `log1p`, `log2`, `log10`, `pow` | 제곱근, 지수, 로그 |
| `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `sinh`, `cosh`, `tanh` | 각도는 라디안 |
| `erf`, `erfc` | 오차 함수. 정규분포는 [`uju.stats`](#uju-stats)에 있습니다 |
| `floor`, `ceil`, `trunc` | `int` 를 냅니다 |
| `fabs`, `fmod`, `copysign` | |
| `isnan`, `isinf`, `isfinite` | `bool` 을 냅니다 |
| `math.pi`, `math.e`, `math.tau`, `math.inf`, `math.nan` | 상수 |

시간에 걸친 계산에는 엔진에 있는 이 함수들의 자체 구현을 씁니다. 표나 계약 필드를 읽는 프로퍼티는 운영체제의 수학
라이브러리를 쓰므로 Windows 와 Linux 사이에서 마지막 비트가 다를 수 있습니다. 인자가 정의역 밖이거나 결과가 너무 크면
엔진은 NaN 이나 무한대를 냅니다. Python 의 `math` 는 오류를 내므로 `uju inspect` 는 거기서 멈춥니다. 아래의 NumPy
함수는 둘 다 NaN 이나 무한대를 냅니다.

모듈은 모델 모듈의 첫머리에서 가져옵니다(`import math`, `import calendar`, `import numpy as np`). 거듭제곱 `**` 는
연산자라 가져올 것이 없습니다.

## NumPy {#numpy}

배열을 NumPy 처럼 계산합니다. 연산자와 함수가 배열 전체를 계산하고, 모양은 같은 브로드캐스팅 규칙으로 맞춥니다.

```python
    def fund_values(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return self.premium * np.array(WEIGHTS)
        return self.fund_values(t - 1) * np.exp(self.log_returns(t)) * (1.0 - FEE)

    def account_value(self, t: int) -> float:
        return np.sum(self.fund_values(t))
```

| 쓰임 | 함수 |
| --- | --- |
| 배열 만들기 | `zeros`, `ones`, `full`, `zeros_like`, `ones_like`, `full_like`, `array`, `arange`, `linspace`, `copy` |
| 모양 바꾸기 | `reshape`, `transpose`, `concatenate`, `outer` |
| 원소마다 | `sqrt`, `exp`, `expm1`, `log`, `log1p`, `log2`, `log10`, `power`, `square`, `sin`, `cos`, `tan`, `arcsin`, `arccos`, `arctan`, `arctan2`, `sinh`, `cosh`, `tanh`, `abs`, `sign`, `floor`, `ceil`, `trunc`, `rint`, `round`, `minimum`, `maximum`, `clip`, `where` |
| 조건 | `isnan`, `isinf`, `isfinite`, `logical_and`, `logical_or`, `logical_xor`, `logical_not` |
| 줄이기 | `sum`, `prod`, `mean`, `var`, `std`, `min`, `max`, `argmin`, `argmax`, `any`, `all`, `count_nonzero` |
| 축을 따라 | `cumsum`, `cumprod`, `diff` |
| 곱과 찾기 | `dot`, `matmul`(또는 `@`), `polyval`, `interp`, `searchsorted` |

- `sum`, `prod`, `mean`, `var`, `std`, `min`, `max`, `any`, `all`, `argmin`, `argmax`, `cumsum`, `cumprod`,
  `clip`, `round`, `copy`, `dot` 은 `x.sum()` 처럼 메서드로도 부릅니다. 배열에는 `shape`, `size`, `ndim`, `T` 가
  있습니다.
- 줄이는 함수는 `axis=` 를, `var` 와 `std` 는 `ddof=` 도 받습니다. `np.zeros` 처럼 배열을 만드는 함수는 `dtype=` 을
  받습니다.
- `np.array([...])` 에는 숫자와 배열, 그리고 `np.array([value for i in range(3)])` 꼴을 씁니다.
- 배열의 모양은 빌드할 때 알 수 있어야 합니다. 상수, `sizes.py` 의 이름, 이런 값을 한 번만 대입한 이름을 씁니다.
  자르는 범위는 실행 중에 달라져도 되므로 `np.sum(x[: t + 1])` 은 허용합니다.
- 조건으로 원소를 골라내는 첨자 `x[x > 1.0]` 은 쓸 수 없습니다. `np.where(x > 1.0, x, 0.0)` 으로 씁니다.
- `x > 1.0` 같은 조건 배열은 `&`, `|`, `^`, `~` 로 합치고, `np.sum` 이나 `np.count_nonzero` 로 세고, `np.any` 와
  `np.all` 로 확인합니다. 수와 계산하면 `(x > 1.0) + 1`, `(x > 1.0) * 0.5` 처럼 0, 1 로 셉니다. 조건 배열끼리,
  그리고 조건 배열과 bool 하나는 더하거나 빼지 않습니다. NumPy 는 그 사이의 `+` 를 `|` 로 계산하는데, bool 하나끼리는
  더하면 2 이기 때문입니다. `np.maximum`, `np.minimum`, `np.clip`, `np.outer`, `np.round`, `np.sign`, `np.diff`,
  `np.dot`, `@` 도 조건 배열만으로는 받지 않습니다. `|`, `&`, `!=` 로 적거나 `np.where(x > 1.0, 1, 0)` 으로 먼저 수로
  바꿉니다.
- `np.rint` 는 NumPy 처럼 정수에도 실수를 냅니다. 첨자로 쓰려면 `int(np.rint(x))` 로 씁니다.
- `with np.errstate(...):` 는 허용합니다. 모델을 Python 으로 실행할 때 NumPy 경고를 끕니다.

### 시나리오 축 배열

시간 메서드는 시나리오를 하나씩 계산합니다. 그래서 그 안에서 시나리오에 따라 다른 값은 숫자이고, 배열에는 한
시나리오의 원소가 들어 있습니다. 모든 시나리오를 담는 배열(`scenario_column`, `lane_at`)은
`Shape(sizes.SCENARIO_LANES)` 를 반환하는 프로퍼티에 두고, 시간 메서드는 `at(array, self.scenario_id)` 로 원소
하나를 읽습니다.

```python
    @property
    def floored_rates(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        out[:] = np.where(self.first_rates > 0.03, self.first_rates, 0.03)
        return out

    def credited_rate(self, t: int) -> float:
        return at(self.floored_rates, self.scenario_id)
```

## uju 라이브러리 {#the-uju-library}

흔히 쓰는 계산의 함수입니다. uju 안에 Python 으로 쓰여 있고, 정의가 부르면 그 정의와 함께 컴파일합니다. 모델 밖에서는
보통의 Python 함수라 노트북에서 시험해 볼 수 있습니다. 모듈이나 함수를 가져와 씁니다.

```python
from uju import finance
from uju.stats import random_normal
```

### `uju.finance` {#uju-finance}

이자율은 한 기간의 실효이자율이고 `cash_flows` 는 1차원 배열입니다. 옵션 함수만 다릅니다. 옵션 함수의 `rate` 와
`dividend` 는 연속복리 연이율입니다.

| 함수 | 결과 |
| --- | --- |
| `rate_over(rate, periods)` | `periods` 기간의 이자율. `rate_over(0.03, 1 / 12)` 는 연 3% 의 월 이자율입니다 |
| `discount_factor(rate, periods)` | `periods` 기간 뒤에 내는 1 의 현재가치 |
| `discount_factors(spot_rates)`, `forward_rates(spot_rates)` | 현물금리 곡선의 할인계수와 한 기간짜리 선도금리 |
| `spot_rates(par_rates)` | 액면금리 곡선에서 구한 현물금리 곡선 |
| `annuity_value(rate, periods, due=False)` | 기간마다 1 을 내는 연금의 현재가치 |
| `level_payment(amount, rate, periods, due=False)` | `amount` 를 갚는 균등 납입액 |
| `present_value(cash_flows, rate, first=0.0)` | 현금흐름의 현재가치. 첫 금액은 `first` 기간 뒤에 냅니다 |
| `duration`, `modified_duration`, `convexity` | 인자는 `present_value` 와 같습니다 |
| `internal_rate(cash_flows, low=-0.5, high=1.0)` | 현재가치가 0 이 되는 이자율 |
| `call_price(spot, strike, years, rate, volatility, dividend=0.0)`, `put_price` | 블랙-숄즈 가격 |
| `call_delta`, `put_delta`, `option_gamma`, `option_vega` | 민감도. 인자는 같습니다 |

### `uju.life` {#uju-life}

`mortality_rates[k]` 는 `k + 1` 년째 초에 살아 있는 사람이 그해에 죽을 확률입니다.

| 함수 | 결과 |
| --- | --- |
| `probability_over(probability, years)` | `years` 년 안에 일어날 확률. `probability_over(q, 1 / 12)` 는 월 확률입니다 |
| `combined_probability(first, second)` | 독립인 두 사건 가운데 하나라도 일어날 확률 |
| `dependent_probability(probability, other)` | 경쟁하는 사건보다 먼저 일어날 확률 |
| `survival_curve(mortality_rates)` | 0, 1, 2, ... 년 뒤에 살아 있을 확률 |
| `life_expectancy(mortality_rates)` | 사는 햇수의 기댓값(온전한 해만 셉니다) |
| `life_annuity_value(mortality_rates, rate)` | 살아 있는 동안 해마다 초에 내는 1 의 현재가치 |
| `life_insurance_value(mortality_rates, rate)` | 죽은 해 말에 내는 1 의 현재가치 |

### `uju.stats` {#uju-stats}

| 함수 | 결과 |
| --- | --- |
| `normal_pdf(x)`, `normal_cdf(x)`, `normal_inverse(probability)` | 표준정규분포 |
| `random_uniform(seed, i, j=0, k=0)` | 0 과 1 사이의 난수 |
| `random_normal(seed, i, j=0, k=0)` | 표준정규 난수 |

난수는 네 정수가 정합니다. 들고 다닐 생성기가 없습니다. 같은 정수를 주면 어떤 순서로 부르든 같은 수가 나옵니다.
시나리오, 달, 자산처럼 그 난수가 어디에 쓰이는지를 정수로 적습니다.

`random_uniform` 은 어느 컴퓨터에서든, 엔진에서든 Python 에서든 비트까지 같은 수입니다. `random_normal` 은 그 수를
`normal_inverse` 에 넣은 값이고, `normal_inverse` 는 꼬리 구간에서 로그를 씁니다. 그래서 엔진과 Python 경로
사이에서, 그리고 [수학 함수](#python-built-ins-and-modules)가 운영체제마다 다른 곳에서는 다른 수학 함수처럼 마지막 비트가 다를 수 있습니다.

```python
    def shock(self, t: int) -> float:
        return random_normal(SEED, self.scenario_id, t)
```

### `uju.dates` {#uju-dates}

연월은 정수 `YYYYMM`, 날짜는 정수 `YYYYMMDD` 입니다.

| 함수 | 결과 |
| --- | --- |
| `add_months(month, count)`, `months_between(first, last)` | 달 수의 계산 |
| `days_in_month(month)` | 그달의 날 수 |
| `add_days(date, count)`, `days_between(first, last)` | 날 수의 계산 |
| `full_years_between(first, last)` | 두 날짜 사이의 만 햇수. 만 나이가 이것입니다 |
| `day_number(date)`, `date_of_day(day)` | 1970-01-01 부터 센 날 수와 그 반대 |

### `uju.linalg` {#uju-linalg}

| 함수 | 결과 |
| --- | --- |
| `cholesky(matrix)` | `L @ L.T` 가 `matrix` 인 아래삼각행렬 `L`. `L @ z` 는 독립인 난수 `z` 에 상관관계를 줍니다 |
| `solve(matrix, values)` | `matrix @ x` 가 `values` 인 `x` |
| `inverse(matrix)` | 역행렬 |

`internal_rate`, `normal_inverse`, `cholesky`, `solve`, `inverse` 는 답이 없으면 이유를 적고 그 계약이 실패합니다.

## 오류 {#errors}

실패를 다루는 문장은 두 가지입니다.

- `try: ... except (ValueError, KeyError, IndexError, FileNotFoundError): ...` 는 실패한 조회를 잡습니다.
- `raise RuntimeError("...")` 나 `raise NotImplementedError("...")` 는 적은 메시지로 그 계약을 실패로 남깁니다.
  엔진은 f-문자열의 식을 채우지 않아서 실행의 실패 기록에는 `no value for age {…}` 로 남습니다. `uju inspect
  policy` 는 Python 으로 계산하므로 값이 들어간 메시지를 출력합니다.

## 선언 {#declarations}

정의 안이 아니라 클래스나 모듈 수준에 씁니다.

### `policy_field` {#policy_field}

```python
issue_age = policy_field(int, default=40, doc="Age at issue")
face_amount = policy_field(float, doc="Death benefit")
plan = policy_field(str, column="plan_code", default="")
```

`policy_field(kind, *, column=None, default=..., doc="")` 는 계약 칸 하나를 읽는 프로퍼티를 선언합니다. 종류는
`float`, `int`, `bool`, `str` 입니다. 기본값이 없으면 없는 칸을 읽는 계약이 실패합니다.

### `lane_axis` 와 `run_axis`

```python
# sizes.py
from uju import lane_axis, run_axis

SCENARIO_LANES = lane_axis()
NUM_FUNDS = run_axis("NUM_FUNDS", 2)
```

- `lane_axis()` 는 실행의 시나리오 수(`[run] num_scenarios`)입니다. 시나리오 축 모양에 씁니다.
- `run_axis(name, default)` 는 `[run.axes]` 가 정할 수 있는 배열 길이입니다. 값마다 한 번 빌드합니다.

### `case`

`@case(Product.X)` 는 한 상품에 적용하는 정의를, 괄호 없는 `@case.default` 는 자기 정의가 없는 상품의 정의를
표시합니다. [상품](../guide/model.md#products)을 참고하세요.

### `Array`, `Shape`, `Record`

```python
from typing import Annotated
from uju import Array, Record, Shape


class Benefit(Record):
    amount: float
    months: int
    plan: str            # 문자 칸은 64글자로 폭이 정해져 있습니다


def cash_flows(self, t: int) -> Annotated[Array[float], Shape(12)]: ...
def benefit(self, t: int) -> Benefit: ...
```

`Array[float]`, `Array[int]`, `Array[bool]` 을 씁니다. `Shape(...)` 에는 축마다 정수 길이를 주고, 보통
`sizes.py` 의 상수를 씁니다.

### `ModelSpec`

클래스의 `uju_spec` 에 대입하는 모델 계약입니다. [모델 계약](modelspec.md)을 참고하세요.
