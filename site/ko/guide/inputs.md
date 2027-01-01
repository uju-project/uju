# 표와 입력

실행은 네 가지 입력을 읽습니다. 계약, 표, 시나리오 표, 실행 설정입니다. 모두 parquet 파일이거나 `uju.toml` 의
항목입니다. 이 쪽은 입력마다 모양과 모델이 읽는 방법을 보여 줍니다.

## 계약

계약은 `[run] policy_dir` 의 parquet 파일이고 계약마다 한 행입니다. 계약 파일에는 키 컬럼이 없습니다.

```python
import pandas as pd

pd.DataFrame(
    {
        "issue_age": [30, 45, 60],
        "face_amount": [100_000.0, 200_000.0, 50_000.0],
        "premium": [1000.0, 5000.0, 2500.0],
        "plan": ["a", "b", "a"],
    }
).to_parquet("data/policies/policies.parquet")
```

- 모델은 `policy_field` 선언이나 `self.policy_field(name, default=...)` 로 컬럼을 읽습니다.
- 숫자는 파일의 자료형과 관계없이 64비트 실수로 읽습니다. `int` 선언은 값이 정수인지 확인합니다. 문자는
  대문자로 바꿉니다. 증권번호 같은 식별자는 문자로 저장합니다.
- 빈 값(null 이나 NaN)은 0 으로, 문자 컬럼에서는 빈 문자로 읽습니다. 값이 하나도 없고 파일에 자료형도 없는
  컬럼(pandas 의 `None` 컬럼)은 읽는 쪽을 따릅니다. `float`·`int`·`bool` 선언이나 숫자 `default=` 로 읽으면 0 이고
  그 밖에는 빈 문자입니다. `default=` 는 컬럼이 없을 때만 쓰이므로, 빈 값이 0 을 뜻하지 않는 데이터라면 실행 전에
  빈 값을 확인합니다.
- 컬럼 이름은 대소문자를 가리지 않습니다. `fund(1)`, `fund(2)`, ... 컬럼은 배열 필드 `fund` 하나로 함께 읽습니다.
  괄호 안의 수가 원소의 번호라서 배열의 길이는 가장 큰 수보다 하나 길고, 컬럼이 없는 원소(여기서는 `fund[0]`)는
  0 입니다. 배열 필드 하나의 컬럼은 모두 숫자이거나 모두 문자입니다. 둘이 섞인 필드가 있으면 실행이 중단됩니다.
- 실행은 폴더의 모든 파일을 파일 이름 순서로 이어 계약 번호를 매깁니다. `uju run --policies 0:10000` 은 파일
  경계와 관계없이 그 번호의 앞 1만 건을 계산합니다.
- 실행 전에 uju 가 모델이 읽는 칸과 파일마다의 컬럼을 대조해 빠진 칸을 경고합니다.

## 표 {#tables}

표는 **인덱스에 키 컬럼을 둔** parquet 파일입니다. 나머지는 값 컬럼입니다.

```python
frame = pd.DataFrame({"age": [20, 21, 22], "qx": [0.0005, 0.00055, 0.0006]})
frame.set_index("age").to_parquet("data/tables/mortality.parquet")
```

인덱스 없이(기본 `RangeIndex` 로) 쓴 파일은 키가 없어 키로 조회할 수 없습니다. CSV 나 Excel 은 `uju data
convert` 가 같은 일을 합니다.

```console
uv run uju data convert rates.csv --out data/tables --keys plan,sex
uv run uju data show data/tables/rates.parquet
```

`uju data show` 는 키 레벨, 값 컬럼, 자료형, 행 수, 중복 키 수를 출력합니다.

### 표 읽기

```python
qx = self.table_lookup("mortality", self.issue_age, "qx")
rate = self.table_lookup("rates", self.plan, self.sex)          # 첫 값 컬럼
name = self.table_lookup_text("plans", self.plan, "name", default="")
last = self.table_cell("curve", self.table_row_count("curve"), "rate")
```

- 키는 키 레벨 순서로 줍니다. 인자 하나를 더 주면 그것이 값 컬럼 이름이고, 주지 않으면 첫 값 컬럼을 읽습니다.
- 표 이름, 키 값, 컬럼 이름은 대소문자를 가리지 않습니다.
- 같은 키의 행이 여럿이면 첫 행을 읽습니다. 빈 칸은 0 으로 읽습니다.
- 아무것도 찾지 못한 조회는 표와 키를 적은 오류로 그 계약을 중단합니다. 행이 없을 수 있는 조회에만
  `default=` 를 줍니다.
- `table_cell` 은 1부터 센 행 번호로 읽습니다. 0 은 마지막 행이고, 음수는 마지막 행에서 거꾸로 셉니다.

### 표를 찾는 곳

`[run] table_dirs` 는 폴더 목록입니다. 표 이름을 이 순서로 찾으므로 앞 폴더의 표가 뒤 폴더의 같은 이름 표를
가립니다. 두 파일의 이름이 대소문자만 달라도 같은 이름입니다. 공유 폴더의 표 몇 개만 바꿔 실행할 때 이 규칙을 씁니다.

```toml
[run]
table_dirs = ['data/override', '\\server\tables\2026-12']
```

한 폴더 안에서 이름이 대소문자만 다른 두 파일은 같은 표 이름입니다. 그런 두 파일이 있는 폴더는 두 파일을 적은
오류로 실행을 멈춥니다. 하나만 남기면 됩니다.

uju 는 표를 풀 하나에 담고, 파일의 해시로 풀을 캐시합니다. 표를 고쳐 저장하면 다음 실행이 풀을 다시 담습니다.
결과마다 `shard.json` 에 그 실행이 실제로 읽은 표와 해시가 적힙니다.

## 전역 표

경비율이나 스위치처럼 실행마다 달라지는 설정은 표 하나에 둘 수 있습니다. 설정마다 한 행, 실행 번호마다 한
컬럼입니다.

| name (인덱스) | run_1 | run_2 |
| --- | --- | --- |
| expense_rate | 0.012 | 0.015 |
| lapse_shock | 1.0 | 1.5 |

```python
    @property
    def expense_rate(self) -> float:
        return self.global_value("expense_rate", default=0.0)
```

표는 `[run] global_table_name` 이 다른 이름을 적지 않으면 `run_settings` 이고, 컬럼은 모델이
`ModelSpec(run_column=...)` 을 적지 않으면 `run_{id}` 입니다. 기본값의 자료형이 값의 자료형을 정합니다.

## 실행 매개변수

실행 매개변수는 모델을 고치지 않고 실행하는 사람이 `uju.toml` 에 적는 스칼라입니다.

```python
    @property
    def year_end_month(self) -> int:
        return self.run_param("year_end_month", 12)
```

```toml
[run.params]
year_end_month = 6
```

이 호출이 곧 선언입니다. 이름과 기본값은 리터럴이어야 하고 기본값이 자료형을 정합니다. 모델이 선언하지 않은
이름을 `[run.params]` 에 적으면 실행이 중단합니다. 값을 바꿔도 다시 빌드하지 않습니다.

## 시나리오 표 {#scenario-tables}

시나리오 표는 시나리오와 달마다 값을 담습니다. **첫 키 레벨이 시나리오 번호**(정수)이고, **컬럼은 연속된 달**을
`YYYYMM` 으로 적습니다.

| scenario | currency | 202612 | 202701 | 202702 | ... |
| --- | --- | --- | --- | --- | --- |
| 1 | usd | 0.031 | 0.032 | 0.030 | ... |
| 2 | usd | 0.028 | 0.027 | 0.029 | ... |
| ... | | | | | |

```python
rows = []
for s in range(1, 1001):
    rows.append({"scenario": s, "currency": "usd", **{m: rate(s, m) for m in months}})
pd.DataFrame(rows).set_index(["scenario", "currency"]).to_parquet("data/scenarios/short_rates.parquet")
```

실행의 시나리오 `s`(`self.scenario_id`, 0부터)는 첫 키 레벨의 `s` 번째 값입니다. 그 레벨의 이름은 보지
않습니다.

읽는 방법은 둘입니다.

- **`grid_ref` 와 `grid_cell`** 은 시나리오와 달마다 칸 하나를 읽습니다. 프로퍼티가 계약마다 한 번 행을 가리키는
  참조를 만들고, 시간 메서드가 그 참조로 읽습니다. 표를 복사하지 않습니다. 파일에는 나머지 키의 조합마다 시나리오마다
  한 행이 있어야 하고, 한 조합의 행은 시나리오 오름차순이고 어느 조합에서나 같은 행 수만큼 떨어져 있어야
  합니다. 시나리오, 나머지 키의 순서로 정렬한 파일과 나머지 키, 시나리오의 순서로 정렬한 파일이 그렇습니다.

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

- **`scenario_column`** 은 한 달의 모든 시나리오 값을 시나리오 축 배열로 반환합니다. 마지막 두 인자가 연도와
  월입니다(`scenario_column_date` 는 둘을 `YYYYMM` 숫자 하나로 받습니다).

    ```python
    @property
    def first_rates(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        out[:] = self.scenario_column("short_rates", "usd", self.valuation_year, self.valuation_month)
        return out
    ```

준 키의 수가 표의 키 레벨 수와 같으면 시나리오 축이 없는 표입니다. 모든 시나리오가 같은 행을 읽습니다. 이런
표는 `grid_cell` 에 시나리오 번호로 `0` 을 줍니다. 그래야 읽는 정의가 시나리오에 따라 달라지는 정의가 되지
않습니다. 시나리오 축이 있는 표에서 시나리오 번호는 `self.scenario_id` 처럼 0부터 세는 번호이고, 첫 키 레벨에 적힌
값이 아닙니다. 표의 시나리오 수를 벗어난 번호는 그 계약을 멈춥니다.

### 시나리오 수

`[run] num_scenarios` 는 실행이 계산하는 시나리오 수입니다. 시나리오가 더 많은 표는 앞의 것만 읽습니다.
시나리오가 모자란 표는 그 표를 실제로 읽은 계약만 실패로 남기므로, 용도가 다른 표들이 한 폴더에 있어도
됩니다. 실행 전에 `uju check` 와 `uju run` 이 모자란 표마다 경고합니다.

시나리오 수는 빌드에 들어가므로 새 수는 한 번 빌드합니다. 시나리오 일부만 실행하려면 `num_scenarios` 는 그대로
두고 구간을 줍니다. `uju run --scenarios 0:100`. 이렇게 실행한 결과는 전체 실행의 한 조각입니다. `by_policy` 와
`by_month` 는 여전히 `num_scenarios` 로 나눈 값이라서, 실행한 시나리오만의 평균이 아닙니다. 더 적은 시나리오의
평균이 필요하면 `num_scenarios` 를 그 수로 정합니다.

## 결과는 평균과 합계입니다

시나리오가 여럿이면 세 결과 파일은 다음처럼 합칩니다.

| 파일 | 한 행 | 내용 |
| --- | --- | --- |
| `*.by_policy.parquet` | 계약 | 기록한 값마다 시나리오 평균 |
| `*.by_scenario.parquet` | 시나리오 | 기록한 값마다 계약에 걸친 합 |
| `*.by_month.parquet` | 월 | 기록한 시계열을 계약에 걸쳐 더하고 시나리오로 평균한 값 |

[실행과 결과](running.md)를 참고하세요.
