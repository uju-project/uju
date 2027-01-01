# 점검과 디버깅

uju 는 실행 전후에 모델을 보는 방법 네 가지를 줍니다. `uju check` 는 실행하지 않고 읽고, `uju inspect` 는 변수
하나나 계약 하나를 보고, `Model.compute` 는 Python 에서 계산하고, [ujuboard](../ujuboard.md) 는 이 모두를
브라우저에서 보여 줍니다.

## `uju check`: 실행하기 전에

```console
uv run uju check
```

`uju check` 는 `uju.toml` 과 모델 소스를 읽어, 빌드나 실행 없이 잘못될 곳을 보고합니다. 항목마다 `[ok]`,
`[info]`, `[warning]`, `[error]` 가운데 하나이고, 오류가 하나라도 있으면 종료 코드 1 입니다. `uju init` 바로 뒤의
오류 목록은 할 일 목록입니다.

| 항목 | 찾는 것 |
| --- | --- |
| 설정 | `uju.toml` 에 빠졌거나, 철자가 틀렸거나, 자료형이 맞지 않는 항목 |
| 실행 입력 | 빠진 평가 시점이나 지평, 없는 표·계약 폴더, `[[run.vars]]` 없음 |
| 반환 타입 | 반환 타입이 없거나 지원하지 않는 정의 |
| 중복 | 한 클래스 안이나 믹스인 사이에서 두 번 정의한 이름 |
| 시간 첨자 | 모든 계약에서 시간 축 밖인 `self.x(t + k)` 나 `self.x(k)` 읽기 |
| 떠도는 `t` | `t` 를 쓰는 프로퍼티(실행하면 `NameError`) |
| 기록 변수 | `[[run.vars]]` 의 이름이 모델의 시간 메서드가 아님 |
| 상품 | 상품을 선언했는데 `[build] products` 에서 고르지 않음 |
| 계약 칸 | 모델이 읽는데 계약 파일에 없는 칸 |
| 표 | 모델이 이름으로 읽는데 없는 표, 또는 키가 호출과 맞지 않는 표 |
| 시나리오 표 | 시나리오가 `num_scenarios` 보다 적은 표 |

`uju check --json` 은 같은 내용을 스크립트용 JSON 문서 하나로 씁니다.

어떤 실수는 `check` 가 보기 전에, 클래스를 만들 때 모델을 멈춥니다. 정의가 아닌 공개 클래스 속성, 프레임워크가
예약한 이름, 상품이 없는 `@case` 가 그렇습니다. 무엇을 바꿀지 적은 `[failed]` 한 줄을 출력합니다.

## `uju inspect var`: 변수 하나

```console
uv run uju inspect var reserve
```

`reserve` 가 정의된 곳, 반환 꼴, 시간 방향, 계약·시나리오에 따라 달라지는지, 무엇을 읽고 무엇이 읽는지, 폐포의
크기를 출력합니다. 빌드가 필요 없습니다. 철자가 틀린 이름에는 비슷한 이름을 제안합니다.

## `uju inspect policy`: 계약 하나를 단계별로 {#inspect-policy}

```console
uv run uju inspect policy 12 --times 0:24
uv run uju inspect policy 12,345 --scenario 3
```

계약을 Python 경로로 계산해 기록 변수마다 평가 시점(time 0)의 값, `--times` 를 주면
달마다의 값 표, 표 조회마다 찾았는지 여부, 첫 예외와 모델 안의 프레임을 출력합니다. `[[run.vars]]` 의 저장
시점은 쓰지 않습니다. `time = 36` 에 저장하는 변수는 `--times 36:37` 을 줘야 그 달의 값이 나옵니다. 실행이
실패한 계약을 알리거나 숫자가 이상해 보일 때 먼저 씁니다.

번호는 계약 폴더의 모든 파일을 파일 이름 순서로 이은 뒤 0부터 센 위치이고, `uju run --policies` 의 번호와
같습니다. 실패 기록과 로그의 줄(`policy_id=`), `by_policy` 의 인덱스는 파일 하나 안의 행 번호입니다. 첫 파일에서는
둘이 같고, 그 뒤의 파일에서는 앞선 파일들의 행 수를 더합니다. 출력의 첫 줄 `== policy 4 → b.parquet row 1` 이 어느
행을 추적하는지 알려 줍니다.

## `Model.compute`: Python 에서

```python
from my_model import Model

model = Model(
    valuation_year=2026,
    valuation_month=12,
    projection_months=240,
    table_dirs=["data/tables"],
    policy_filepath="data/policies/policies.parquet",
)
model.policy_id = 0
result = model.compute(["reserve"])
print(result.reserve[:12])
```

`compute` 는 이름을 준 변수와 그 변수에 필요한 것을 `uju inspect policy` 와 같은 해석기로 계산하고 NumPy 레코드로
반환합니다. 정의에 중단점을 걸고 한 줄씩 따라갈 수 있습니다. `policy_id`, `scenario_id`, `table_dirs` 를 바꾸면
그 값에 기대는 캐시만 지웁니다.

## `uju doctor`: 머신 점검

```console
uv run uju doctor
```

모델이 돌기는 하는데 계속 느리거나 한 머신에서만 실패하면 원인은 머신인 경우가 많습니다. 쓸 수 없는 캐시
폴더, Windows 에 너무 긴 경로, 없는 컴파일러, 모자란 메모리나 디스크가 그 예입니다. `uju doctor` 는 모델과 설정
파일 없이 이것들을 점검합니다.

## 자주 만나는 메시지

| 메시지 | 할 일 |
| --- | --- |
| `Choose [build] products (candidates: ...)` | 모델이 상품을 선언했습니다. 빌드할 상품을 `[build] products` 에 적습니다. |
| `Recorded variable X is a definition computed by the host, so the engine cannot aggregate it` | `X` 가 표나 계약 칸을 직접 읽거나, 문자를 다루거나, `try` 가 있거나, `calendar.monthrange` 를 부릅니다. 그 부분을 프로퍼티로 옮기고 `X` 는 그 프로퍼티를 읽게 합니다. 메시지 아랫줄이 어느 쪽인지 알려 줍니다. |
| `the time of x() is outside the time axis` | 시간 축의 마지막 달의 `x(t + 1)` 이나, `n` 이 시간 축의 길이 이상인 `x(n)` 을 읽었습니다. 경계 검사를 둡니다. |
| `lookup failed keys=(...)` | 표에 그 키의 행이 없습니다. 표를 고치거나, 행이 없을 수 있으면 `default=` 를 줍니다. |
| `N fields are not in policy file ...` | 계약 파일에 모델이 읽는 컬럼이 없습니다. 파일을 고치거나, 원래 없는 칸이면 `ModelSpec(optional_policy_fields=...)` 에 적습니다. |
| `outside the output list: X` | `X` 가 `ModelSpec(outputs=...)` 에 없어 목록과 `X` 로 한 번 빌드합니다. 피하려면 `X` 를 목록에 넣습니다. |

빌드는 컴파일할 수 없는 꼴을 쓴 정의에서도 중단합니다. 메시지가 정의, 줄, 꼴, 이유를 적습니다. 허용하는 꼴은
[모델 문법](../reference/grammar.md)에 있습니다.
