# 모델 작성

모델은 `Uju` 를 상속한 클래스 `Model` 하나를 가진 Python 패키지입니다. 이 쪽은 그 클래스에 쓸 수 있는 것을
다룹니다. 함수 전체 목록은 [함수](../reference/functions.md)에, 정의에 쓸 수 있는 꼴은
[모델 문법](../reference/grammar.md)에 있습니다.

## 패키지

```text
my-model/                  작업 폴더(uju init 이 만듭니다)
  pyproject.toml
  uju.toml                 설정: 평가 시점, 폴더, 저장할 변수
  CHANGELOG.md             릴리스 노트. uju publish 가 읽습니다
  data/
    tables/  scenarios/  policies/
  my_model/                모델 패키지
    __init__.py            Model 과 __version__ 을 공개합니다
    records.py             Record 클래스(선택)
    enums.py               IntEnum 클래스(선택)
    sizes.py               배열 길이와 축(선택)
```

uju 는 모델 폴더 바로 아래에서 `Model` 을 공개하는 패키지 하나를 찾습니다. 패키지 이름을 적는 설정은 없습니다.
`records.py`, `enums.py`, `sizes.py` 는 관례입니다. 파일이 있으면 `uju check` 와 `uju format` 이 살피고, 빌드는
정의가 실제로 쓰는 객체를 따라갑니다.

## 정의

공개된 `@property` 와 `(self, t)` 를 받는 공개 메서드가 모두 정의입니다. 정의마다 반환 타입이 필요합니다.

```python
from uju import Uju


class Model(Uju):
    @property
    def qx_m(self) -> float:
        annual = self.table_lookup("mortality", self.issue_age, "qx")
        return 1.0 - (1.0 - annual) ** (1.0 / 12.0)

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)
```

| 반환 타입 | 값 |
| --- | --- |
| `float`, `int`, `bool` | 숫자 하나 |
| `str` | 문자 하나 |
| `Annotated[Array[float], Shape(n, ...)]` | 크기가 정해진 배열(`Array[int]`, `Array[bool]` 도 됩니다) |
| `Record` 의 하위 클래스 | 이름 있는 칸 여러 개 |

프로퍼티는 계약마다 한 번 계산합니다. 시간 메서드는 달마다 값이 하나입니다. 모델 안에서 정의를 부르면
(`self.in_force(t - 1)`) 그 값을 읽습니다. uju 가 알맞은 순서로 먼저 계산해 둡니다.

`uju check` 와 빌드가 지키게 하는 규칙입니다.

- 공개 이름은 한 번만 정의합니다. `Model` 의 믹스인 둘이 같은 이름을 정의하면 조용히 덮어쓰지 않고 오류로
  봅니다. 상품마다 정의를 나누려면 `@case` 를 씁니다.
- 믹스인도 `class ProductLogic(Uju):`, `class Model(ProductLogic, Uju):` 처럼 `Uju` 를 상속합니다. `@case` 정의는
  `Uju` 하위 클래스의 본문에서만 모입니다.
- 공개 클래스 속성은 정의여야 합니다. 상수는 `sizes.py` 같은 모듈에 둡니다.
- 프레임워크가 쓰는 이름(`policy_field`, `table_lookup`, `scenario_id` 등)은 모델에서 다시 정의할 수 없습니다.

## 시간

`t` 는 평가 시점부터 센 달입니다. `t = 0` 이 평가 시점이고 `t = 11` 은 11개월 뒤입니다. (시간 축이 계약 시작에서
출발하는 모델은 `calc_origin` 으로 평가 시점을 옮깁니다. [모델 계약](../reference/modelspec.md)을 참고하세요.)

루프의 방향은 메서드가 읽는 것에서 정해집니다.

```python
    def in_force(self, t: int) -> float:
        # 자신의 과거(t - 1)를 읽으므로 순방향으로 계산합니다.
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def reserve(self, t: int) -> float:
        # 자신의 미래(t + 1)를 읽으므로 역방향으로 계산합니다.
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

- **경계를 막습니다.** `t = 0` 의 `t - 1` 과 마지막 달의 `t + 1` 은 시간 축 밖입니다. 축 밖을 읽은 계약은
  `IndexError` 로 실패로 남습니다. 순방향 점화식은 `if t == 0:` 으로, 역방향은
  `if t >= self.projection_months - 1:` 로 시작합니다.
- **메서드마다 방향은 하나입니다.** 자신의 과거와 미래를 함께 읽으면 오류입니다. 다른 메서드의 반대 방향을
  읽는 것은 됩니다. uju 가 그 메서드의 루프 전체를 먼저 계산합니다.
- **정해진 시점도 읽을 수 있습니다.** `self.in_force(0)` 이나 `self.discount(12)` 는 시점 하나를 읽습니다. 이렇게
  시간 메서드를 읽는 프로퍼티는 그 메서드의 루프가 끝난 뒤에 계산합니다.
- **지평.** 시간 축의 길이는 `[run] projection_months` 이고, 모델이 `calc_end_max` 를 적었으면 그 값입니다.
  지평 밖은 계산하지 않습니다. 그래서 `self.discount(12)` 처럼 정해진 시점을 읽으려면 지평이 그 시점까지 닿아야
  합니다.

## 모든 모델이 읽을 수 있는 값

| 이름 | 값 |
| --- | --- |
| `self.projection_months` | 평가 시점부터의 지평(개월) |
| `self.valuation_year`, `self.valuation_month` | 평가 시점 |
| `self.run_id` | 계산 중인 실행 번호(`[run] run_ids`) |
| `self.policy_id` | 계약 파일 안에서 계약의 행 번호(0부터) |
| `self.policy_file_stem` | 확장자를 뗀 계약 파일 이름(대문자) |
| `self.scenario_id` | 계산 중인 시나리오(0부터) |

## 계약 칸

계약은 `[run] policy_dir` 의 parquet 파일의 한 행입니다. 모델이 읽는 칸은 클래스 첫머리에 선언합니다.

```python
from uju import Uju, policy_field


class Model(Uju):
    issue_age = policy_field(int, default=40, doc="Age at issue")
    face_amount = policy_field(float, doc="Death benefit")
    premium = policy_field(float, default=0.0)
    plan = policy_field(str, default="")
```

줄마다 같은 이름의 컬럼을 읽는 프로퍼티가 됩니다(`column="..."` 을 주면 그 컬럼을 읽습니다).

| 종류 | 값 | 컬럼이 없고 기본값도 없으면 |
| --- | --- | --- |
| `float` | 숫자 | 그 칸을 읽는 계약이 칸 이름을 적은 오류로 실패합니다 |
| `int` | 정수. 값이 정수가 아니면(소수) 그 계약이 실패합니다 | 같음 |
| `bool` | 0 이 아니면 참 | 같음 |
| `str` | 대문자로 바꾼 문자 | 같음 |

파일의 빈 값(null 이나 NaN)은 종류와 관계없이 0 으로, 문자 컬럼에서는 빈 문자로 읽습니다. 빈 값으로는 계약이
실패하지 않고 `default=` 도 쓰이지 않습니다. 기본값은 파일에 그 컬럼이 없을 때만 쓰입니다.

칸 이름을 실행 중에 알 수 있을 때는 프로퍼티 몸통에서 `self.policy_field(name, default=...)` 로 읽습니다. 데이터에
원래 없을 수 있는 칸은 `ModelSpec(optional_policy_fields=(...))` 에 적습니다. 그러면 경고가 안내로 낮아집니다.

## 표

```python
    @property
    def qx(self) -> float:
        return self.table_lookup("mortality", self.issue_age, "qx")
```

표는 인덱스에 키 컬럼을 둔 parquet 파일입니다. 키를 키 레벨 순서로 주고 마지막에 값 컬럼을 줍니다. 표 이름,
키, 컬럼은 대소문자를 가리지 않습니다. 조회에서 아무것도 찾지 못하면 `default=` 를 주지 않은 한 그 계약을
중단합니다. 표, 전역 표, 실행 매개변수, 시나리오 표는 [표와 입력](inputs.md)에서 다룹니다.

**입력은 프로퍼티에서 읽습니다.** 시간 메서드 안에서 표나 계약 칸을 읽으면 그 메서드는 호스트 정의가 됩니다.
엔진 전에 달마다 계산하고, 기록 변수가 될 수 없습니다(빌드가 그렇게 알리고 중단합니다). 입력은 프로퍼티에서
읽고 시간 메서드는 그 프로퍼티를 읽게 합니다.

## 배열과 Record

정의 하나에서 값 여러 개를 반환하려면 배열이나 `Record` 를 씁니다.

```python
# records.py
from uju import Record


class Account(Record):
    value: float
    charges: float
```

```python
from typing import Annotated

from uju import Array, Shape, carry_into, put, return_value

from . import records, sizes


class Model(Uju):
    def account(self, t: int) -> records.Account:
        rec = return_value(records.Account)
        if t == 0:
            rec.value = self.premium
            return rec
        carry_into(rec, self.account(t - 1))
        rec.charges = rec.value * self.expense_rate / 12
        rec.value = (rec.value - rec.charges) * (1.0 + self.short_rate(t) / 12)
        return rec

    def fund_values(self, t: int) -> Annotated[Array[float], Shape(sizes.NUM_FUNDS)]:
        out = return_value()
        for i in range(sizes.NUM_FUNDS):
            put(out, i, self.account(t).value / sizes.NUM_FUNDS)
        return out
```

- `return_value()` 는 0 으로 채운 배열 반환의 저장소를, `return_value(MyRecord)` 는 Record 반환의 저장소를
  반환합니다. 정의마다 한 번 부르고, 모든 길에서 값을 `return` 합니다. 엔진에서는 출력 칸 그 자체라 복사가
  없습니다. 정의 안에서 Record 를 생성자로 만들 수는 없습니다.
- `carry_into(rec, self.account(t - 1))` 는 지난달의 Record 를 이번 달 Record 에 복사합니다. 값을 바꾸기 전에
  부릅니다. Record 가 시간에 걸쳐 값을 이어 가는 방법입니다.
- `put(array, i, value)` 는 배열 밖 쓰기를 버리고 `at(array, i)` 는 배열 밖에서 0 을 읽습니다. 그래서 배열
  끝을 넘는 첨자 계산에 따로 경계 검사를 두지 않아도 됩니다. 음수 첨자는 Python 처럼 뒤에서 세므로(`-1` 이
  마지막 원소), 0 아래로 내려갈 수 있는 첨자에는 `if i >= 0` 이 필요합니다.
- 지역 작업 배열은 `np.zeros(n)` 이나 `np.zeros((n, m))` 입니다.

배열은 NumPy 처럼 통째로 계산할 수도 있습니다. 위 `fund_values` 의 본문은
`return np.full(sizes.NUM_FUNDS, self.account(t).value / sizes.NUM_FUNDS)` 한 줄로 쓸 수 있습니다.
[수식, 배열, 시뮬레이션](math.md)에 더 있습니다.

## 시나리오

확률 모델은 시나리오 표를 읽습니다. 시나리오를 직접 또는 다른 정의를 거쳐 읽는 정의는 시나리오마다 한 번,
나머지는 계약마다 한 번 계산합니다.

```python
    @property
    def rate_ref(self) -> Annotated[Array[int], Shape(5)]:
        # 표 short_rates 의 통화 usd 행을 가리키는 참조입니다.
        out = return_value()
        self.grid_ref(out, "short_rates", "usd")
        return out

    def short_rate(self, t: int) -> float:
        month = self.valuation_year * 12 + self.valuation_month + t
        return self.grid_cell(self.rate_ref, self.scenario_id, month)
```

시나리오 수는 `[run] num_scenarios` 입니다. 모든 시나리오에 걸친 배열이 필요한 모델은 `sizes.py` 에 시나리오 축을
선언하고 모양으로 씁니다.

```python
# sizes.py
from uju import lane_axis, run_axis

SCENARIO_LANES = lane_axis()           # 이번 실행의 시나리오 수
NUM_FUNDS = run_axis("NUM_FUNDS", 2)  # [run.axes] 가 정하는 축 길이. 기본값 2
```

```python
    @property
    def first_rates(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        out[:] = self.scenario_column("short_rates", "usd", self.valuation_year, self.valuation_month)
        return out
```

시나리오 표의 모양은 [표와 입력](inputs.md#scenario-tables)에 있습니다.

## 실행 매개변수와 축

- `self.run_param("year_end_month", 12)` 는 `[run.params]` 의 값을, 없으면 기본값을 읽습니다. 이 호출이 곧
  선언이므로 이름과 기본값은 리터럴로 씁니다. 값을 바꿔도 다시 빌드하지 않습니다.
- `sizes.py` 의 `run_axis("NUM_FUNDS", 2)` 는 실행이 `[run.axes]` 로 바꿀 수 있는 배열 길이를 선언합니다. 길이는
  빌드에 들어가므로 값마다 한 번 컴파일합니다.

## 상품 {#products}

상품마다 정의가 다르면 `@case` 로 나누고 모델 계약에 상품을 선언합니다.

```python
import enum

from uju import ModelSpec, Uju, case


class Product(enum.IntEnum):
    TERM = 1
    SAVINGS = 2


class Model(Uju):
    uju_spec = ModelSpec(
        products=Product,
        product_files={"term_policies": Product.TERM, "savings_policies": Product.SAVINGS},
    )

    @case(Product.TERM)
    def benefit(self, t: int) -> float:
        return self.face_amount

    @case(Product.SAVINGS)
    def benefit(self, t: int) -> float:
        return self.account(t).value

    @case.default
    def benefit(self, t: int) -> float:
        return 0.0
```

- `[build] products`(또는 `uju build --products`)가 빌드할 상품을 고릅니다. 상품마다 그 상품의 정의만으로 엔진을
  따로 빌드합니다.
- 계약의 상품은 계약 파일 이름에서 `product_files` 로 정해집니다.
- `@case.default` 는 자기 정의가 없는 상품의 정의입니다.

## 모델 계약

`uju_spec = ModelSpec(...)` 은 모델이 프레임워크에 자신을 알리는 한 곳입니다. 출력 목록, 상품, 시간 축의 시작과
끝, 없어도 되는 계약 칸, 계약 사이에 나를 값, 전역 표의 컬럼을 적습니다. [모델 계약](../reference/modelspec.md)을
참고하세요.

## 정의가 할 수 없는 것

정의는 C 로 바뀌어야 하므로 Python 의 부분집합입니다. 람다, 값으로 쓰는 리스트와 사전, 다른 패키지의 함수, 정의 안의
import, `self` 를 다른 함수에 넘기는 꼴은 거절합니다. 빌드가 정의, 줄, 이유를 출력하고 중단하며, Python 으로 몰래
돌아가는 경로는 없습니다. 허용하는 꼴은 [모델 문법](../reference/grammar.md)에 있습니다.

## 작업 순서

1. 반환 타입을 붙여 정의를 씁니다.
2. `uju check` 를 실행합니다. 오류 목록이 아직 할 일의 목록입니다.
3. `uju inspect policy 0 --times 0:24` 나 [ujuboard](../ujuboard.md)에서 계약 하나를 봅니다.
4. `uju.toml` 에 `[[run.vars]]` 를 적고 `uju run` 을 실행합니다.
5. `uju compare` 로 이전 결과와 비교합니다.
