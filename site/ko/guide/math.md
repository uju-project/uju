# 수식, 배열, 시뮬레이션

처음부터 쓰는 모델에는 표 읽기 말고도 확률 분포, 금리 곡선, 행렬, 난수가 필요합니다. 이 쪽은 그런 수식을 쓰는 법을
설명합니다. 함수의 전체 목록은 [함수](../reference/functions.md)에, 허용하는 꼴은
[모델 문법](../reference/grammar.md)에 있습니다.

## 배열을 통째로 계산하기

연산자와 NumPy 함수는 배열 전체를 계산합니다. 원소를 도는 루프를 쓰지 않아도 됩니다.

```python
import numpy as np


class Model(Uju):
    def fund_values(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return self.premium * np.array(WEIGHTS)
        return self.fund_values(t - 1) * np.exp(self.log_returns(t)) * (1.0 - FEE)

    def account_value(self, t: int) -> float:
        return np.sum(self.fund_values(t))

    def largest_share(self, t: int) -> float:
        return np.max(self.fund_values(t)) / self.account_value(t)
```

모양이 다른 배열은 NumPy 의 브로드캐스팅 규칙대로 맞춥니다. `x[1:]` 과 `x[::-1]` 은 일부를 고르고,
`np.where(x > 0.0, x, 0.0)` 은 원소마다 값을 고릅니다. 엔진은 `a * np.exp(b) + c` 를 원소를 도는 루프 하나로
계산합니다. 단계마다 배열을 새로 만들지 않고, 여러 시나리오를 한꺼번에 계산합니다.

엔진은 실행 전에 메모리를 잡아 두므로, 배열의 모양은 빌드할 때 알 수 있어야 합니다. 상수, `sizes.py` 의 이름,
다른 배열의 `len(x)` 를 쓸 수 있습니다.

## 여러 달의 값 모으기

`sum`, `min`, `max`, `any`, `all` 은 범위를 돌며 값을 모읍니다. 첨자로 시간 메서드를 읽을 수 있습니다.

```python
    @property
    def premium_total(self) -> float:
        return sum(self.premium_due(t) for t in range(self.projection_months))

    def lowest_value_so_far(self, t: int) -> float:
        return min(self.account_value(k) for k in range(t + 1))
```

둘째 정의는 달마다 값을 `t + 1` 개 읽습니다. 투영 기간이 길면 점화식이 빠릅니다. 앞 달의 결과를 그대로 쓰기
때문입니다.

```python
    def lowest_value_so_far(self, t: int) -> float:
        if t == 0:
            return self.account_value(0)
        return min(self.lowest_value_so_far(t - 1), self.account_value(t))
```

## 함수 직접 쓰기

여러 정의가 같은 수식을 쓰면 모델 패키지에 함수로 씁니다. 엔진이 모델과 함께 컴파일합니다.

```python
def tiered_fee(amount: float, limit: float, low: float, high: float) -> float:
    """`amount` 가운데 `limit` 까지는 `high`, 나머지는 `low` 의 요율로 떼는 수수료입니다."""
    return high * min(amount, limit) + low * max(amount - limit, 0.0)
```

함수는 인자와 모듈 상수만 읽고 `self` 는 읽지 못합니다. 보통의 Python 함수이므로 노트북이나 단위 테스트에서 불러
확인할 수 있습니다.

## 라이브러리 쓰기

많은 모델에 필요한 계산은 uju 가 함수로 제공합니다.

| 모듈 | 하는 일 |
| --- | --- |
| [`uju.finance`](../reference/functions.md#uju-finance) | 이자율 변환, 연금, 현재가치, 듀레이션, 금리 곡선, 옵션 가격 |
| [`uju.life`](../reference/functions.md#uju-life) | 연 확률을 월 확률로 바꾸기, 경쟁 위험, 생존 곡선, 생명연금과 생명보험 |
| [`uju.stats`](../reference/functions.md#uju-stats) | 정규분포와 난수 |
| [`uju.dates`](../reference/functions.md#uju-dates) | `202612` 같은 정수로 쓴 연월과 날짜 |
| [`uju.linalg`](../reference/functions.md#uju-linalg) | 촐레스키 분해, 연립방정식, 역행렬 |

```python
from uju.finance import discount_factor, rate_over
from uju.life import dependent_probability, probability_over


class Model(Uju):
    @property
    def monthly_rate(self) -> float:
        return rate_over(self.yearly_rate, 1 / 12)

    def monthly_deaths(self, t: int) -> float:
        death = probability_over(self.mortality_rate(t), 1 / 12)
        surrender = probability_over(self.surrender_rate(t), 1 / 12)
        return self.policies(t) * dependent_probability(death, surrender)
```

이 함수들은 모델과 같은 문법의 Python 으로 쓰여 있습니다. 무엇을 계산하는지 열어 볼 수 있고, 모델에 복사해 고쳐 쓸
수도 있습니다.

## 시뮬레이션하기

시나리오가 꼭 표에서 올 필요는 없습니다. 시나리오 번호로 난수를 고르면 시나리오 하나가 모의 경로 하나입니다.

```python
from uju.linalg import cholesky
from uju.stats import random_normal


class Model(Uju):
    @property
    def loading(self) -> Annotated[Array[float], Shape(3, 3)]:
        return cholesky(np.array(CORRELATION))

    def prices(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return np.ones(3)
        numbers = np.array([random_normal(SEED, self.scenario_id, t, asset) for asset in range(3)])
        volatility = np.array(VOLATILITY) / math.sqrt(12.0)
        drift = RATE / 12.0 - 0.5 * volatility**2
        return self.prices(t - 1) * np.exp(drift + volatility * (self.loading @ numbers))
```

- `random_normal(seed, i, j, k)` 의 값은 네 정수가 정합니다. 모델의 난수마다 다른 정수를 주세요. 위에서는 시나리오,
  달, 자산입니다. 그러면 언제 어느 컴퓨터에서 실행해도, `uju inspect` 로 보아도 같은 경로가 나옵니다(마지막 비트
  정도의 차이는 있을 수 있습니다. [`uju.stats`](../reference/functions.md#uju-stats) 참고).
- `[run] num_scenarios` 가 경로의 수입니다. `uju run` 이 계약마다 적는 시나리오 평균이 시뮬레이션으로 구한
  값입니다.
- `t` 의 판단은 그 앞의 경로 전체와 계약의 상태에 따라 달라질 수 있습니다. 상태는 `t - 1` 을 읽는 시간 메서드로
  씁니다.

저장소의 `examples/worst-of-note` 가 이런 모델의 완성본입니다. 자산 세 개에 연결된 조기상환 노트의 가치를 구하고,
시뮬레이션이 맞는지 `uju.finance` 의 옵션 가격과 비교합니다.
