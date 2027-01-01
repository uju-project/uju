# 빠른 시작

작은 정기보험 모델을 처음부터 끝까지 실행합니다. 1분쯤 걸립니다.

## 예제 받기

예제는 저장소의 `examples/term-life` 에 있습니다.

```console
git clone https://github.com/uju-project/uju uju
cd uju/examples/term-life
uv sync
```

폴더에는 다섯 가지가 있습니다.

| 파일 | 내용 |
| --- | --- |
| `term_life/__init__.py` | 모델입니다. 클래스 하나에 정의가 열한 개 있습니다. |
| `uju.toml` | 설정입니다. 평가 시점, 입력 위치, 저장할 변수를 적습니다. |
| `make_data.py` | 예제 입력을 만듭니다. |
| `pyproject.toml` | 프로젝트의 의존성입니다. |
| `README.md` | 예제 안내입니다. |

## 입력 만들기

```console
uv run python make_data.py
```

parquet 파일 두 개가 생깁니다.

- `data/tables/mortality.parquet` 은 표입니다. 인덱스가 키 컬럼 `age` 이고 값 컬럼은 `qx` 하나입니다.
- `data/policies/policies.parquet` 에는 계약 세 건이 한 행씩 있습니다. 컬럼은 `age`, `term_months`,
  `face_amount`, `premium` 입니다.

## 모델 읽기

```python
class Model(Uju):
    @property
    def age(self) -> int:
        return int(self.policy_field("age", default=0))

    @property
    def qx_m(self) -> float:
        annual = self.table_lookup("mortality", self.age, "qx")
        return 1.0 - (1.0 - annual) ** (1.0 / 12.0)

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        if t >= self.term_months:
            return 0.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def reserve(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

- `@property` 는 시간과 무관한 값입니다. `age` 는 계약의 컬럼을 읽고 `qx_m` 은 표를 조회합니다.
- `t` 를 받는 메서드는 달마다의 값입니다. `t = 0` 이 평가 시점입니다.
- `in_force` 는 자신의 과거 `t - 1` 을 읽고, `reserve` 는 자신의 미래 `t + 1` 을 읽습니다. 어느 방향으로
  반복할지는 적지 않습니다. uju 가 소스에서 읽습니다.

## 점검

```console
uv run uju check
```

`uju check` 는 아무것도 실행하지 않고 모델과 설정을 분석합니다. 중복 정의, 빠진 입력, 모델과 맞지 않는
설정을 알려 줍니다.

## 실행

```console
uv run uju run
```

첫 실행은 모델을 컴파일하므로 몇 초가 걸립니다. 그 뒤로는 모델이 바뀔 때까지 컴파일한 엔진을 다시 씁니다.
결과는 `out/` 에 저장됩니다.

```python
import pandas as pd

print(pd.read_parquet("out/1/policies.by_policy.parquet")[["reserve"]])
```

| 파일 | 한 행 | 내용 |
| --- | --- | --- |
| `policies.by_policy.parquet` | 계약 | 저장한 값마다 시나리오 평균 |
| `policies.by_scenario.parquet` | 시나리오 | 저장한 값마다 계약에 걸쳐 더한 값 |
| `policies.by_month.parquet` | 월 | 저장한 변수의 시계열을 시나리오로 평균하고 계약에 걸쳐 더한 값 |

무엇을 저장할지는 `uju.toml` 의 `[[run.vars]]` 목록이 정합니다.

```toml
[[run.vars]]
name = "reserve"
time = 0

[[run.vars]]
name = "net_cash_flow"
range = { start = 0, end = 228, step = 12 }
```

## 계약 하나 들여다보기

```console
uv run uju inspect policy 0
```

`uju inspect policy` 는 컴파일한 엔진을 쓰지 않고 계약 하나를 Python 으로 계산해, 기록 변수마다 평가 시점
(time 0)의 값과 읽은 표를 출력합니다. `time = 12` 에 저장하는 변수처럼 다른 달의 값은 `--times 12:13` 을 더해
봅니다. 숫자가 이상해 보일 때 씁니다.

## 다음

- [모델 작성](guide/model.md)은 프로퍼티, 시간 메서드, 표, 시나리오, 상품을 다룹니다.
- [uju 의 작동 방식](how-it-works.md)과 [빠른 이유](performance.md)는 클래스가 어떻게 실행되는지 설명합니다.
- [함수](reference/functions.md)는 정의에서 부를 수 있는 함수를 모두 나열합니다.
- [ujuboard](ujuboard.md)는 같은 모델을 브라우저에서 보여 줍니다.
