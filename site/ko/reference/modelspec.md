# 모델 계약

모델은 자신에 대한 사실을 한곳에 적습니다. 모델 클래스에 대입하는 `ModelSpec` 인 `uju_spec` 입니다. 여기
적는 것은 모두 모델의 사실이므로, 기계마다 다른 `uju.toml` 이 아니라 버전이 붙어 모델과 함께 배포되는 모델
소스에 둡니다.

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

`ModelSpec` 은 키워드 인자만 받고, 모델을 import 할 때 검사합니다. 잘못 적은 항목은 그 이름을 적고 곧바로
멈춥니다.

| 항목 | 기본값 | 뜻 |
| --- | --- | --- |
| `outputs` | `()` | 실행이 기록할 수 있는 시간 메서드. 빌드 하나가 모두 계산하므로 `[[run.vars]]` 에서 그중 무엇을 골라도 다시 컴파일하지 않음. 없으면 빌드는 실행이 기록하는 것만 계산함 |
| `calc_origin` | `""` | 모델의 시간 축에서 평가 시점의 위치. 비우면 축이 평가 시점에서 시작함 |
| `calc_end` | `""` | 계약의 계산이 끝나는 곳(그 달은 빼고). 비우면 시간 축의 끝 |
| `calc_end_max` | `None` | 시간 축의 길이. 어떤 계약도 넘지 않는 위 한계. 없으면 `[run] projection_months` |
| `products` | `()` | 상품. enum 클래스나 값의 모음. `@case` 가 이것으로 정의를 고르고, `[build] products` 가 이 중에서 고름 |
| `product_files` | `{}` | 계약 파일 이름(확장자 없이, 대소문자 무관) → 그 파일의 상품 |
| `optional_policy_fields` | `()` | 데이터에 일부러 없을 수 있는 계약 칸. 없으면 경고 대신 정보로 알림 |
| `carry_across_policies` | `()` | Python 으로 계산할 때, 의존하는 칸이 같은 동안 앞 계약의 값을 그대로 쓰는 속성. 엔진은 쓰지 않음 |
| `run_column` | `"run_{id}"` | `global_value` 가 읽는 전역 표의 열. 실행 번호 자리에 `{id}` |

## 계산 범위

많은 모델은 시간 축을 평가 시점이 아니라 계약 시작에서 엽니다. 그러면 `calc_origin` 에 그 축에서 평가
시점을 담은 속성의 이름을 적습니다.

```python
    @property
    def months_since_issue(self) -> int:
        return (self.valuation_year - self.inception_year) * 12 + self.valuation_month - self.inception_month

    @property
    def term_months(self) -> int:
        return self.term_years * 12
```

- `calc_origin` 과 `calc_end` 는 `name`, `name + k`, `name - k`, 정수 `k` 꼴로 씁니다. `name` 은 모든
  상품에 있는 모델의 `@property` 입니다.
- 결과는 늘 평가 시점 기준입니다. `[[run.vars]]` 의 `time = 0` 과 `by_month` 의 0번 줄은 모든 계약에서 평가
  시점이므로, 경과 기간이 다른 계약도 그대로 더해집니다.
- 평가 시점 앞의 달도 계산합니다. 적립금 같은 값은 계약 시작부터 쌓아야 하기 때문입니다. `calc_end` 는 계약이
  끝난 뒤를 잘라 냅니다. 그 뒤의 값은 식이 무엇이든 0 입니다. 끝난 뒤가 이미 0 인 모델에서는 값을 바꾸지 않고 일만
  줄입니다.
- 축이 계약 시작에서 열리면 `calc_end_max` 를 꼭 적습니다. 그렇지 않으면 축이 `projection_months` 달뿐이라
  긴 계약이 만기 전에 잘립니다.
- 평가 시점이 `calc_end` 와 같거나 그 뒤인 계약(만기가 평가월이거나 이미 지난 계약)은 계산할 달이 없습니다. 값은
  모두 0 이고 실패한 계약이 아닙니다. `calc_origin` 이 음수인 계약(평가 시점 뒤에 시작하는 계약)은 0 으로 읽습니다.

빌드 기록에 읽은 범위가 찍히므로, 평가 시점이 뜻한 곳에 있는지 확인할 수 있습니다.

## 계약 사이에 값 이어 쓰기

```python
    uju_spec = ModelSpec(carry_across_policies=("premium_rates",))
```

이제 `premium_rates` 는 그것이 의존하는 계약 칸이 앞 계약과 달라질 때만 다시 계산합니다. uju 가 의존 그래프에서
그 칸을 찾으므로 속성 이름만 적으면 됩니다. 그 칸으로 계약을 정렬해 두면 다시 쓰는 일이 늘어납니다.

이 설정은 `uju inspect` 와 ujuboard 처럼 Python 이 모델을 계산하는 곳에 적용됩니다. `uju run` 이 쓰는 엔진은 계약마다
다시 계산하므로, 실행의 속도와 값은 이 설정으로 달라지지 않습니다.
