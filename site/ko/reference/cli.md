# 명령

`uju --help` 와 `uju <명령> --help` 가 모든 옵션과 함께 같은 정보를 출력합니다. 이 쪽은 전체를 훑어보는
안내입니다.

## 모든 명령의 옵션

| 옵션 | 뜻 |
| --- | --- |
| `-C DIR`, `--directory DIR` | 작업 폴더, 곧 `uju.toml` 이 있는 폴더. 없으면 지금 폴더에서 위로 찾음 |
| `--model DIR` | 모델 폴더, 곧 모델 패키지가 바로 아래 있는 폴더. 없으면 `uju.toml` 의 `[model] path`, 그것도 없으면 작업 폴더 |
| `-q`, `--quiet` | 마지막 `[done]` 줄과 경고·오류만 |
| `-v`, `--verbose` | 평소에 빼는 줄까지 |

이 옵션은 명령 앞에 써도 뒤에 써도 됩니다. `uju -C runs/2026-12 run` 은 `uju run -C runs/2026-12` 와
같습니다. `uju.toml` 안의 상대 경로는 작업 폴더 기준이고, 명령 줄의 상대 경로는 지금 폴더 기준입니다.

출력 줄은 `[ok]`, `[info]`, `[skip]`, `[warning]`, `[error]`, `[failed]`, `[done]` 표식으로 시작합니다.
`--json` 이 있는 명령은 스크립트를 위해 stdout 에 JSON 문서 하나를 씁니다. 종료 코드는 같습니다.

## 프로젝트와 설정

| 명령 | 하는 일 |
| --- | --- |
| `uju init [DIR]` | 모델 프로젝트를 만듭니다: 패키지, `uju.toml`, `pyproject.toml`, `CHANGELOG.md`, 데이터 폴더. 설치 없이 `uvx uju init my-model` 로도 실행합니다. |
| `uju config init` | 주석이 달린 `uju.toml` 을 씁니다. |
| `uju config show [--json]` | 적용되는 설정과 각 값을 어디서 얻었는지 출력합니다. |
| `uju config check` | `uju.toml` 을 알려진 설정과 대조합니다. 철자가 틀린 키는 오류입니다. |
| `uju config migrate` | 모든 값을 지키면서 `uju.toml` 을 지금 구조로 다시 씁니다. |
| `uju format [--check]` | 믹스인의 정의와 `records.py`, `enums.py`, `sizes.py` 의 항목을 정렬합니다. |

## 점검과 들여다보기

| 명령 | 하는 일 |
| --- | --- |
| `uju check [--json]` | 실행하지 않고 설정과 모델을 점검합니다. 오류가 하나라도 있으면 종료 코드 1. |
| `uju inspect var NAME` | 변수 하나: 정의된 곳, 꼴과 방향, 읽는 것, 읽히는 곳. |
| `uju inspect policy N[,N] [--times A:B[:S]] [--scenario S] [--run-id R]` | 계약을 Python 경로로 계산하고 값, 조회, 첫 예외를 출력합니다. |
| `uju doctor [--json]` | 이 기계를 점검합니다: Python, uju, 컴파일러, 캐시 폴더, 메모리, 디스크. 프로젝트가 없어도 됩니다. |

## 빌드와 실행

| 명령 | 하는 일 |
| --- | --- |
| `uju run` | 계산하고 결과를 씁니다. 캐시에 없으면 빌드합니다. |
| `uju build [DIR] [--products P] [--vars V]` | 들여다보거나 옮길 수 있는 폴더에 엔진을 빌드합니다. |
| `uju index [DIR]` | 빌드 폴더의 의존 그래프와 메타데이터만 씁니다. 컴파일하지 않아 빠릅니다. |
| `uju retry OUT_DIR [--out DIR]` | 결과 폴더에서 실패한 계약만 다시 계산해 고칩니다. |
| `uju merge OUT_DIR... --out DIR` | 나눠 실행한 결과를 합칩니다. 빈 곳, 겹침, 섞인 입력이 있으면 중단합니다. |
| `uju compare A B [--rtol R] [--atol A]` | 두 결과 폴더를 비교합니다. 다르면 종료 코드 1. |
| `uju export OUT_DIR --out FILE` | 결과를 Excel 통합 문서 하나(`.xlsx`)나 CSV 파일(`.csv`)로 씁니다. |

`uju run` 의 옵션:

| 옵션 | 뜻 |
| --- | --- |
| `--vars NAME[,NAME]` | `[[run.vars]]` 대신 기록할 것: `NAME`, `NAME(N)`, `NAME(start:end:step)` |
| `--policies A:B`, `--scenarios A:B` | 이번 실행의 범위. 0부터 세고 끝은 빼는 구간 |
| `--out DIR` | `[run] out_dir` 대신 쓸 결과 폴더 |
| `-j [N]`, `--jobs [N]` | 이 기계의 워커 수. `N` 이 없으면 코어와 메모리가 허락하는 만큼 |
| `--chunk-size N` | `-j` 일 때 샤드 하나의 계약 수 |
| `--keep-parts` | 합친 뒤에도 샤드 폴더를 남김 |
| `--build-dir DIR` | `uju build` 가 만든 폴더를 그대로 실행 |
| `--no-build` | 캐시에 없으면 빌드하지 않고 중단 |
| `--cache-dir DIR` | `UJU_CACHE_DIR` 이나 사용자 캐시 대신 쓸 캐시 루트 |

## 데이터

| 명령 | 하는 일 |
| --- | --- |
| `uju data convert FILE --out DIR [--keys K1,K2]` | CSV 나 Excel 을 parquet 로 바꿉니다. `--keys` 가 인덱스가 됩니다. |
| `uju data show PATH [--json]` | parquet 파일의 키, 열, 형식, 행 수, 중복 키를 출력합니다. |

## 모델과 캐시

| 명령 | 하는 일 |
| --- | --- |
| `uju publish --out ROOT [--check]` | 모델 패키지를 릴리스 노트, 파일 해시와 함께 `ROOT/<버전>/` 에 둡니다. 덮어쓰지 않습니다. |
| `uju cache show` | 캐시 루트, 그 루트를 얻은 곳, 빌드 항목과 표 풀을 보여 줍니다. |
| `uju cache prune`, `uju cache clean` | 오래된 캐시 항목이나 모든 항목을 지웁니다. |
| `uju cache dir` | 스크립트를 위해 캐시 루트 경로만 출력합니다. |

## 종료 코드

| 코드 | 뜻 |
| --- | --- |
| 0 | 끝남 |
| 1 | 오류, 또는 출력이 다름(`compare`) |
| 2 | 사용법 오류 |
| 3 | 끝났지만 일부 계약이 실패함 |
| 130 | Ctrl-C 로 멈춤 |

## 환경 변수

uju 가 따로 두는 환경 변수는 캐시 루트를 정하는 `UJU_CACHE_DIR` 하나입니다. 결과를 바꾸는 것은 모두 `uju.toml` 과
명령 줄에서 오고 환경에서 오지 않으므로, 어떤 기계에 남은 변수가 그 기계의 숫자를 바꿀 수 없습니다. `.env`
파일은 읽지 않습니다.
