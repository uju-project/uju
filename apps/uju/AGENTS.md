# uju 에이전트 가이드

`apps/uju` 에만 해당하는 규칙입니다. 사용법과 동작 원리는 [README.md](README.md) 에 있습니다.

| 규칙 | 위치 |
| :--- | :--- |
| 모델이 지켜야 할 프레임워크 계약 | 스킬 [model-contract](../../.agents/skills/model-contract/SKILL.md) |
| 빌드 캐시와 빌드 폴더 | [src/uju/build/AGENTS.md](src/uju/build/AGENTS.md) |
| 실행 입력, 샤드와 병합, 재시도, 비교 | [src/uju/run/AGENTS.md](src/uju/run/AGENTS.md) |

## 작업 폴더와 uju.toml

- 작업 폴더는 `uju.toml` 이 있는 폴더입니다. 실행 위치에서 위로 올라가며 찾거나 `-C` 로 정합니다. `uju.toml` 의 상대 경로는 작업 폴더 기준이고, CLI 인자의
  상대 경로는 실행 위치 기준입니다. 우선순위는 CLI 인자, `uju.toml`, 코드 기본값 순서입니다.
- **경로 값은 작은따옴표로 적습니다.** TOML 의 큰따옴표는 Windows 경로의 `\` 를 이스케이프로 읽습니다. `configfile.format_string`, `uju init`, 템플릿이 모두 이렇게 씁니다.
- **새 설정은 `uju.config.OPTIONS` 와 `config_template.toml` 에 함께 적습니다.** 템플릿의 주석은 모든 사용자의 `uju.toml` 에 들어가므로
  사용법만 적습니다.
- **환경 변수는 경로만 정합니다**(`UJU_CACHE_DIR` 하나이고 `.env` 는 읽지 않습니다). 노드에 남은 환경 변수가 계산 값을 바꾸면 알아차릴 수 없습니다.
- 모델 패키지는 작업 폴더 바로 아래에서 찾습니다. 패키지 이름을 적는 설정이나 옵션은 두지 않습니다.

## 패키지 층

`src/uju` 의 모듈은 자기보다 아래 층만 import 합니다. 아래부터 최상위 모듈, `analysis/`·`ir/`, `compute`·`compiler/`, `build/`, `run/`,
`doctor`·`modelload`, `cli/` 순서이고, `tables/` 는 `Uju` 보다 아래입니다. `ir/` 와 `compiler/` 는 `analysis/` 를 import 하지 않습니다.
`tests/test_package_layers.py` 가 일부를 검사합니다.

- **`uju.cli` 는 CLI 안에서만 import 합니다.** 점검은 아래 층이 하고 CLI 는 결과를 출력합니다. 그래서 `uju check` 와 실행 전 점검의 문구가 같고, 보드가 CLI 없이 같은 점검을 부릅니다.
- **서브패키지의 `__init__.py` 에는 설명 한 줄만 둡니다.** 이름을 다시 내보내면 모듈 하나를 import 할 때 패키지 전체를 읽습니다. `uju.run.preflight` 처럼 한 단위로 쓰는 패키지는 예외입니다.
- **옮긴 이름의 별칭을 남기지 않습니다.** 별칭이 있으면 테스트의 `monkeypatch.setattr(이전 모듈, …)` 이 아무 효과 없이 통과합니다.
- **밑줄 이름은 그 모듈 안에서만 씁니다.** 예외는 실행기가 부르는 `Uju` 의 메서드(`_get_flat_tables` 등)입니다.
- 최상위 모듈을 서브패키지로 묶지 않습니다.

검사 함수의 이름은 하는 일에 맞춰 시작합니다. `validate_` 는 어기면 예외를 내고, `check_` 는 결과를 값으로 반환하고, `require_` 는 없으면 중단하고, `verify` 는 산출물을 지문과 비교합니다.

## 오류 없이 틀리는 곳

- **표 풀(`tables.flat.FlatTables`)의 배열은 모두 읽기 전용입니다.** 풀을 만드는 코드는 반환하기 전에 `tables.flat.readonly_tables` 를 부릅니다.
- **uju 소스 지문은 `build.cache.uju_package_dir`(`uju.__file__` 의 부모)에서 셉니다.** `Path(__file__).parent` 로 적으면 함수를 하위 폴더로 옮겼을 때 그 폴더만 세게 되어, 이전 uju 로 만든 빌드를 그대로 씁니다.
- **소스 폴더 `src/uju/build/` 는 이름이 `.gitignore` 의 `build/` 와 같습니다.** ruff 같은 도구에서 `build` 를 이름으로 제외하면 이 폴더가 검사에서 빠집니다.

## 모델 발행 (`uju publish`)

- 배포 단위는 모델 패키지 폴더 하나이고 `<버전>/<패키지>/` 에 둡니다. `[model] path` 는 버전 폴더를 가리킵니다.
- 버전은 패키지 `__init__.py` 의 `__version__` 입니다. **발행은 버전을 올리지 않습니다.** 번호를 매기는 방법은 모델을 관리하는 쪽이 정합니다.
- 발행은 버전 폴더에서 `publish.owned_names` 의 세 이름만 씁니다. 다른 파일은 바꾸지 않습니다. `--force` 는 두지 않습니다. 같은 버전으로 다시 발행하려면
  사용자가 세 이름을 지웁니다.
- `uju run` 과 `uju check` 는 `publish.json` 의 다이제스트가 파일과 다르면 중단합니다. `publish.json` 이 없으면 개발 중인 폴더로 봅니다.
- 모델이 쓰는 외부 패키지는 함께 배포되지 않습니다. 노드의 환경에는 uju 만 있습니다.
