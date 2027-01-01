# 실행과 결과

## 명령 하나로 실행

```console
uv run uju run
```

`uju run` 은 `uju.toml` 의 `[run]` 을 읽고, 모델을 찾고, 캐시에 이 조합의 빌드가 없으면 빌드한 뒤 모든 계약,
시나리오, 실행 번호를 계산합니다. 필요한 설정은 다음과 같습니다.

```toml
[run]
valuation_year = 2026
valuation_month = 12
projection_months = 240
table_dirs = ['data/tables']
policy_dir = 'data/policies'
out_dir = 'out'
run_ids = [1]
num_scenarios = 1

[[run.vars]]
name = "reserve"
time = 0

[[run.vars]]
name = "net_cash_flow"
range = { start = 0, end = 228, step = 12 }
```

`[[run.vars]]` 는 저장할 것의 목록입니다. 항목마다 시간 메서드 이름과 `time`, `times`(목록), `range`(`start`,
`end`, `step`) 가운데 정확히 하나를 적습니다. `time = 0` 이 평가 시점입니다. 한 변수에 항목을 여럿 둘 수 있고, 두 번
적힌 시점은 한 번만 저장합니다. 실행 한 번만 명령줄에서 목록을 바꿀 수 있습니다.

```console
uv run uju run --vars "reserve,net_cash_flow(0:228:12)"
```

명령줄의 구간은 양 끝을 포함합니다. 설정 전체는 [설정](../reference/config.md)에 있습니다.

## 실행이 쓰는 것

```text
out/
  run.log                         실행 전체의 로그
  shard.json                      이 실행이 다룬 범위. uju merge 와 uju retry 가 읽습니다
  1/                              실행 번호마다 폴더 하나
    run.log
    policies.by_policy.parquet
    policies.by_scenario.parquet
    policies.by_month.parquet
```

`--jobs` 로 실행하면 실행 번호마다의 `run.log` 는 없고 워커마다의 로그가 `worker-logs/<워커>.log` 로 남습니다.
`uju retry` 는 `retry.log` 를 더하고, 실행 번호가 여럿이면 실행 번호마다 `retry.<실행 번호>.log` 를 더합니다.

계약 파일마다 파일 세 개가 생깁니다.

| 파일 | 한 행 | 내용 |
| --- | --- | --- |
| `by_policy` | 계약 | 저장한 값마다 시나리오 평균 |
| `by_scenario` | 시나리오 | 저장한 값마다 계약에 걸친 합 |
| `by_month` | 평가 시점 뒤의 달 | 저장한 변수의 시계열을 계약에 걸쳐 더하고 시나리오로 평균한 값 |

```python
import pandas as pd

print(pd.read_parquet("out/1/policies.by_policy.parquet"))
```

### 그룹

`[run] group_by` 에 계약 컬럼을 적으면 값이 같은 계약을 `by_scenario` 와 `by_month` 의 한 행으로 더하고, 그룹
값이 세 파일 인덱스의 앞 레벨이 됩니다.

```toml
[run]
group_by = ['plan']
```

### Excel 과 CSV

```console
uv run uju export out --out out/result.xlsx      # 통합 문서 하나, 출력마다 시트 하나
uv run uju export out --out out/csv/result.csv   # 출력마다 CSV 파일 하나
```

## 계약이 실패하면

계약 하나의 예외가 실행을 멈추지 않습니다. 그 계약은 `shard.json` 의 `failed_policies` 에 파일(`file`), 그 파일
안의 행 번호(`policy_id`), 예외(`error`)와 함께 기록되고, `by_policy` 의 행은 NaN 이 되며, 합계에서 빠집니다.
실행은 종료 코드 3 으로 끝납니다.

1. Python 경로로 계약을 추적합니다. `uv run uju inspect policy 1234` 는 첫 예외와 모델의 줄을 출력합니다. 기록의
   번호는 파일 안의 행 번호이고 `uju inspect policy` 는 모든 파일을 이어서 세므로, 첫 파일이 아니면 앞선 파일들의
   행 수를 더합니다([번호가 다른 까닭](checking.md#inspect-policy)).
2. 원인을 고칩니다. 표에 빠진 행이 그 예입니다.
3. 실패한 계약만 다시 계산해 그 폴더를 그 자리에서 고칩니다.

    ```console
    uv run uju retry out
    ```

`uju retry` 는 모델이나 설정이 그 폴더를 만든 실행과 다르면 시작하지 않습니다. 그래서 고친 값에 두 모델이
섞이지 않습니다.

## 한 머신의 모든 코어

```console
uv run uju run --jobs        # 코어와 메모리가 허용하는 만큼의 워커
uv run uju run --jobs 8      # 워커 8개
```

실행을 작은 구간으로 자릅니다. 워커마다 모델, 표, 엔진을 한 번 읽은 뒤 구간을 하나씩 받아 계산하고, 끝에 구간을
합칩니다. 워커가 죽으면 나머지 구간은 끝까지 계산하고, uju 가 잃은 구간만 계산하는 명령과 전체를 합치는 명령을
출력합니다.

## 직접 나눠 실행하기

```console
uv run uju run --policies 0:50000 --out out/a
uv run uju run --policies 50000: --out out/b
uv run uju merge out/a out/b --out out/all
```

구간은 0부터 세고 끝을 포함하지 않습니다(`[start, stop)`). `--policies` 는 `policy_dir` 의 모든 파일을 파일 이름
순서로 이은 계약 번호이고, `--scenarios` 는 시나리오 번호입니다. 구간마다 계약 번호와 시나리오 번호는 절대값을
유지하므로, `self.policy_id` 를 읽는 모델도 어떻게 나눠도 같은 값을 얻습니다.

결과가 모두 합계이므로 구간을 더하면 전체 실행과 같습니다(합계는 반올림만큼 다를 수 있습니다.
[두 결과 비교](#comparing-two-results) 참고). `uju merge` 는 구간이 빈틈과 겹침 없이 범위를
덮는지, 같은 모델·표·평가 시점으로 계산했는지 확인하고, 아니면 쓰지 않고 중단합니다.
[ujucluster](../ujucluster.md) 가 이 나누기를 여러 머신에서 합니다.

## 두 결과 비교 {#comparing-two-results}

```console
uv run uju compare out/new out/ref
```

`by_policy` 는 바이트까지 같아야 합니다. `by_scenario` 와 `by_month` 는 상대 허용 오차 1e-12 로 비교합니다.
`--rtol` 과 `--atol` 은 세 출력에 규칙 하나를 적용합니다. 모두 규칙 안이면 종료 코드 0, 아니면 1 이라서
`uju compare` 를 모델 변경의 관문으로 쓸 수 있습니다.

`by_scenario` 와 `by_month` 는 값을 차례로 더한 합계입니다. 그래서 같은 실행을 다르게 나눈 두 결과(`--jobs`,
`--policies`, `--scenarios`, 재시도)는 반올림만큼 다르고, 그 차이는 더한 값의 수(계약 × 시나리오)에 따라
커집니다. 한 번에 실행한 결과와 재 보면 시나리오가 하나이고 계약이 수천에서 수십만 건일 때 1e-15 에서 1e-13
안팎, 시나리오가 20,000개일 때 1e-12 에서 1e-10 안팎이었습니다. 뒤쪽은 기본 규칙 밖입니다. 이런 실행은 허용 오차를 넓혀
비교합니다.

```console
uv run uju compare out/jobs out/serial --rtol 1e-9
```

계약으로 나눈 실행은 `by_policy` 가 바이트까지 같습니다. 시나리오로 나눈 실행은 `by_policy` 의 행도 구간의
합이라서 `--rtol` 이 필요합니다.

## 모델 발행

다른 사람이 실행할 모델은 버전 폴더에 발행합니다.

```console
uv run uju --model my-model publish --out \\server\models
```

- 버전은 패키지 `__init__.py` 의 `__version__` 입니다. 발행 전에 올리고 커밋합니다.
- 릴리스 노트는 `CHANGELOG.md` 의 그 버전 절입니다. 절이 없으면 발행하지 않습니다.
- 패키지를 통째로 복사하고, `publish.json` 에 파일마다 해시를 기록합니다. 이미 발행한 버전 폴더는 덮어쓰지
  않습니다.

작업 폴더는 그 폴더를 가리킵니다.

```toml
[model]
path = '\\server\models\1.2.0'
```

`uju run` 은 파일을 `publish.json` 과 대조하고, 하나라도 다르면 중단합니다. 조합마다 첫 실행이 로컬 캐시에
빌드하고, 그 뒤로는 그 빌드를 씁니다.

## 종료 코드

| 코드 | 뜻 |
| --- | --- |
| 0 | 끝났습니다. |
| 1 | 오류입니다. 잘못된 설정, 빌드할 수 없는 모델, 다른 출력 등. |
| 2 | 명령줄 사용 오류입니다. |
| 3 | 끝났지만 일부 계약이 실패했습니다(`uju run`, `uju merge`, `uju retry`). |
| 130 | Ctrl-C 로 멈췄습니다. |
