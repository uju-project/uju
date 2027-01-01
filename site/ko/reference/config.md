# 설정(`uju.toml`)

`uju.toml` 은 사람이 고치는 유일한 설정 파일입니다. 작업 폴더에 두며, 모든 명령은 지금 폴더에서 위로 올라가며
이 파일을 찾습니다(`-C` 를 주면 그 폴더). `uju init` 과 `uju config init` 이 주석이 달린 파일을 씁니다.

- **우선순위:** 명령 줄 옵션, 그다음 `uju.toml`, 그다음 코드의 기본값.
- 파일 안의 **경로**는 작업 폴더 기준입니다. 작은따옴표로 `'C:\data'` 처럼 씁니다. 큰따옴표는 `\` 를
  이스케이프로 읽어 Windows 경로가 깨집니다.
- **인코딩:** BOM 없는 UTF-8. UTF-16 이나 BOM 이 붙은 파일은 읽지 않고, 어떻게 저장하면 되는지 안내합니다.
- **모르는 키가 있으면 실행을 중단합니다.** 그렇지 않으면 철자가 틀린 키가 무시되고 기본값이 쓰이므로,
  `uju check`, `uju run`, `uju config check` 가 오류로 보고합니다.
- `uju config show` 가 적용되는 모든 값과 그 값이 파일에서 왔는지 기본값인지 출력합니다.
- 새 uju 버전에서 구조가 바뀌면 `uju config migrate` 가 값을 지키면서 파일을 다시 씁니다.
- `uju.toml` 은 기계마다, 실행마다 다르므로 커밋하지 않습니다. 모델에 속하는 것(상품, 시간 축, 출력)은 대신
  [모델 계약](modelspec.md)에 둡니다.

## `[model]`

| 키 | 뜻 |
| --- | --- |
| `path` | 실행할 모델 폴더. 보통 `uju publish` 가 만든 버전 폴더(`'\\server\models\1.2.0'`). 없으면 작업 폴더 바로 아래의 모델 패키지. `--model` 이 우선합니다. |

## `[build]`

| 키 | 뜻 |
| --- | --- |
| `dir` | `uju build` 와 `uju index` 가 쓰는 폴더. |
| `products` | 상품을 선언한 모델에서 빌드할 상품. 그런 모델에는 꼭 적습니다. `--products` 가 우선합니다. |

## `[run]`

| 키 | 뜻 |
| --- | --- |
| `valuation_year`, `valuation_month` | 평가 시점. 꼭 적습니다. |
| `projection_months` | 평가 시점부터 계산할 달 수. 꼭 적습니다. 만기까지 가려면 모델의 `calc_end_max` 이상. |
| `table_dirs` | 표를 찾을 폴더 목록. 앞의 폴더가 우선합니다. |
| `global_table_name` | `global_value` 가 읽는 표. 경로가 아니라 표의 이름입니다. 기본값 `run_settings`. |
| `run_ids` | 계산할 실행 번호. 번호마다 결과가 따로 생깁니다. |
| `num_scenarios` | 시나리오 수. 빌드에 들어가므로 새 값이면 한 번 빌드합니다. 기본값 1. |
| `policy_dir` | 계약 parquet 파일 폴더. |
| `out_dir` | 결과의 루트 폴더. |
| `group_by` | `by_scenario` 와 `by_month` 를 묶을 계약 칸. |
| `policies`, `scenarios` | 이번 실행의 범위 `[start, stop)`. 보통은 명령 줄에서 줍니다. |

### `[run.axes]`

모델이 `run_axis` 로 선언한 축의 폭. 값마다 한 번 빌드합니다.

```toml
[run.axes]
NUM_FUNDS = 4
```

### `[run.params]`

모델이 `self.run_param` 으로 읽는 매개변수의 값. 값을 바꿔도 다시 빌드하지 않습니다.

```toml
[run.params]
year_end_month = 6
```

## `[[run.vars]]`

실행이 기록할 것. 변수마다 블록을 하나씩 되풀이합니다. 블록마다 시간 메서드 이름과 `time`, `times`, `range`
중 꼭 하나를 적습니다.

```toml
[[run.vars]]
name = "reserve"
time = 0                                  # 평가 시점

[[run.vars]]
name = "premiums"
times = [0, 3, 6, 9, 12]

[[run.vars]]
name = "claims"
range = { start = 0, end = 120, step = 12 }
```

`time = k` 는 `projection_months` 보다 작아야 합니다. `uju run --vars` 가 한 번의 실행에서 이 목록을
대신합니다.

## 전체 예

```toml
[model]
path = '\\server\models\1.2.0'

[build]
products = ["term", "savings"]

[run]
valuation_year = 2026
valuation_month = 12
projection_months = 1200
table_dirs = ['data/scenarios', 'data/tables']
run_ids = [1, 2]
num_scenarios = 1000
policy_dir = 'data/policies'
out_dir = 'data/runs'
group_by = ['plan']

[run.params]
year_end_month = 12

[[run.vars]]
name = "reserve"
time = 0

[[run.vars]]
name = "net_cash_flow"
range = { start = 0, end = 1188, step = 12 }
```
