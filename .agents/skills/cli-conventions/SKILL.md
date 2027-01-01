---
name: cli-conventions
description: >-
  uju·ujuboard·ujucluster 세 실행 파일이 함께 쓰는 CLI 규약(R1~R10)입니다. 서브커맨드·옵션·도움말·메시지·
  종료 코드·--json 출력을 더하거나 바꿀 때, 또는 CLI 를 호출하는 스크립트를 쓸 때 읽습니다.
---

# CLI 규약

세 실행 파일 `uju`, `ujuboard`, `ujucluster` 는 **같은 뜻에 같은 이름**을 씁니다. 규약은 이 스킬에만 적습니다.

- 인자 문법은 `uju.cli.args`, 출력과 종료 코드는 `uju.cli.output` 이 구현합니다. `ujuboard` 와 `ujucluster` 도 이 모듈을 씁니다. `uju` 는 두 앱을 모릅니다.
- 기계로 확인할 수 있는 규칙은 `apps/uju/tests/clirules.py` 가 검사합니다.

## 명령과 옵션

- **R1 동사는 서브커맨드, 대상은 위치 인자, 조절은 옵션입니다.** 옵션에 동사를 숨기지 않습니다. 서버를 시작하지 않고 CSV 를 쓰는 일은 `ujuboard` 의 옵션이 아니라 `export` 명령입니다.
- **R2 `check` 는 읽기만 하고, 문제가 있으면 종료 코드가 0 이 아닙니다.** 그래서 `check` 는 언제나 CI 에 넣을 수 있습니다. 알려 주기만 하고 언제나 0 을 반환하는 명령은 `show` 로 부르거나 다른 이름을 붙입니다.
- **R3 모든 실행 파일이 `-C/--directory` 와 `--version` 을 갖습니다.** `-C` 는 서브커맨드의 앞뒤 어디에 적어도 같습니다. 서로 다른 폴더를 둘 적으면 사용법 오류입니다. 생략하면 실행 위치에서 위로 올라가며 설정 파일을 찾습니다. 설정이 필요한 명령이 찾지 못하면 어디를 찾았는지 적고 중단합니다. 빈 설정이나 기본값으로 계속하지 않습니다.
- **R4 `config` 의 하위 명령은 `init`(`--force`), `migrate`, `show`(`--raw`), `check` 입니다.** 자기 설정 파일이 없는 `ujuboard` 는 `config` 를 두지 않습니다.
- **R5 쓸 경로는 `--out` 입니다.** `--out` 으로 시작하는 이름을 다른 뜻으로 쓰지 않습니다.
- **R6 단수형은 값 하나이고 복수형은 쉼표 목록입니다**(`--product NAME`, `--products A,B`). 한 옵션에 두 이름을 함께 두지 않습니다. `nargs="+"` 는 뒤의 위치 인자까지 읽으므로 쓰지 않습니다.
- **R7 구간의 이름은 `policies` 와 `scenarios` 입니다.** 옵션, `uju.toml` 의 `[run]`, `shard.json` 이 같은 이름을 씁니다. 값의 문법(`0:10000`)이 구간이므로 이름에 `slice` 를 붙이지 않습니다.
- **R8 켜고 끄는 옵션은 네 가지 모양입니다.** 덮어쓰기는 `--force`, 쓰지 않고 검증하기는 `--check`, 기본으로 켜진 것을 끄기는 `--no-<명사>`, 기본으로 꺼진 것을 켜기는 긍정형 한 낱말(`--raw`, `--wait`)입니다. 프로세스 수는 `-j/--jobs [N]` 이고, 값을 생략하면 메모리와 코어 수로 정합니다. `uju run` 은 `-j` 가 없으면 프로세스 하나로 실행합니다. 산출물을 나누고 합치는 일은 사용자가 켭니다.
- **R9 설정에 있는 값을 CLI 가 다시 받지 않습니다.** CLI 는 어느 구간, 어느 버전처럼 이번에 고르는 값만 받습니다. 그래서 `uju run` 에는 `[run]` 의 계산 조건을 바꾸는 옵션이 없습니다. 주소, 포트, 워커 수처럼 프로세스와 함께 끝나고 산출물에 영향이 없는 값은 받습니다. 한 번만 쓰려고 CLI 로 준 값이 빌드 폴더에 남아 다음 실행의 기본값이 된 적이 있어서 정한 규칙입니다.
- **R10 도움말에는 생략했을 때의 동작을 `Default: …` 문장으로 적습니다.** 기본값, 다음 우선순위의 설정, 기능이 꺼진다는 사실 가운데 해당하는 것을 적습니다. 우선순위가 여러 단계면 모두 적습니다. 코드에 있는 기본값은 상수를 f-string 으로 넣습니다.
- **옵션 이름을 줄여서 받지 않습니다.** 줄인 이름을 받으면 같은 글자로 시작하는 옵션을 추가할 때 그 이름을 쓰던 스크립트가 실패합니다.
- **서버를 시작하는 방법은 실행 파일마다 하나입니다.** 켜 둘 프로그램이 하나뿐인 `ujuboard` 는 서브커맨드 없이 시작하고 `serve` 가 없습니다. `agent` 도 있는 `ujucluster` 는 `ujucluster serve` 로 시작합니다. 서브커맨드가 없는 호출을 받는 것은 `ujuboard` 뿐입니다.

최상위 파서는 `uju.cli.args.CommandParser` 로 만듭니다. 서브커맨드 묶음에는 `metavar` 를 적습니다(최상위 `COMMAND`, 그 아래 `ACTION`).

## 위치 인자와 metavar

- 대문자로 적습니다. 쉼표 목록은 같은 이름을 두 번 적습니다(`NAME[,NAME]`).
- 대상에 따라 받는 값이 다르면 `|` 로 나누어 모두 적습니다. `uju inspect` 의 둘째 인자는 `NAME|POLICY[,POLICY]` 입니다. `POLICY` 는 전역 계약 번호입니다.
- 폴더는 어떤 폴더인지 이름으로 구별합니다. `DIR` 은 쓰지 않습니다.

| metavar | 폴더 | 쓰는 곳 |
| :--- | :--- | :--- |
| `WORK_DIR` | `uju.toml` 이 있는 작업 폴더 | `uju -C`, `ujuboard -C`, `ujucluster submit` |
| `APP_DIR` | 다른 설정 파일이 있는 폴더, 새로 만들 프로젝트 | `ujucluster -C`, `uju init` |
| `MODEL_DIR` | 모델 패키지가 바로 아래에 있는 폴더 | `--model` |
| `MODEL_ROOT` | 버전 폴더들이 있는 폴더 | `uju publish --out` |
| `BUILD_DIR` | 빌드 폴더(`index/` 가 있는 곳) | `uju build`, `uju index`, `--build-dir` |
| `OUT_DIR` | 실행 산출물(`shard.json` 이 있는 곳) | `uju run --out`, `uju retry`, `uju merge`, `uju compare`, `uju export` |
| `CACHE_DIR` | 캐시 루트 | `--cache-dir` |
| `TABLE_DIR` | 표 parquet 의 폴더 | `uju data convert --out` |

## 메시지

- **메시지, 도움말, 예외 문구는 영어입니다.** 서버가 화면으로 보내는 문구와 `uju init` 이 쓰는 파일도 영어입니다. 문체와 용어는 [glossary.md](glossary.md) 를 따릅니다.
- 스크립트가 grep 할 수 있는 결말과 오류 줄에만 태그를 붙입니다. 진행 상황에는 붙이지 않습니다.

| 태그 | 뜻 | 출력 | `-q` 일 때 |
| :--- | :--- | :--- | :--- |
| `[ok]` | 점검 항목이 통과함 | stdout | 출력하지 않음 |
| `[info]` | 알아야 하지만 잘못은 아님 | stdout | 출력하지 않음 |
| `[skip]` | 할 일이 없어 건너뜀 | stdout | 출력하지 않음 |
| `[done]` | 명령이 할 일을 마침 | stdout | 출력 |
| `[warning]` | 계속하지만 사람이 알아야 함 | stderr | 출력 |
| `[error]` | 이 항목이 실패함 | stderr | 출력 |
| `[failed]` | 명령이 실패로 끝남 | stderr | 출력 |

- **출력 양은 전역 옵션 `-q/--quiet` 와 `-v/--verbose` 가 조절합니다.** 서브커맨드의 앞뒤 어디에 적어도 같고, 이 두 글자를 다른 뜻으로 쓰지 않습니다. 둘을 함께 적으면 사용법 오류입니다. `-v` 는 적은 횟수를 세므로 `-vv` 도 받습니다.
- **`-q` 는 설명만 줄입니다.** 명령이 답으로 출력하는 것(`uju cache dir` 의 경로, `config show` 의 내용, `uju inspect` 의 표)은 그대로 출력합니다. `--json` 문서와 종료 코드도 달라지지 않습니다.
- 진행 상황은 `narrate`, `-v` 에서만 볼 줄은 `detail` 로 출력합니다.

## 종료 코드

스크립트와 스케줄러가 이 값으로 판단하므로 뜻을 넓히지 않습니다.

| 코드 | 뜻 |
| :--- | :--- |
| 0 | 성공. `check` 는 통과 |
| 1 | 실패. `check` 가 문제를 찾은 것과, 명령이 스스로 중단한 것도 같습니다 |
| 2 | 사용법 오류. argparse 가 인자를 거절했을 때만 씁니다 |
| 3 | 부분 성공. 산출물은 있지만 실패한 계약이 있습니다(`uju.run.manifest.EXIT_PARTIAL`). `uju run`, `uju retry`, `uju merge` 만 씁니다 |
| 130 | Ctrl-C 로 중단 |

- 세 실행 파일은 명령을 `uju.cli.output.exit_code` 로 실행합니다. 이 함수가 예상된 오류와 Ctrl-C 를 `[failed]` 한 줄과 종료 코드로 바꿉니다. 예상된 오류의 traceback 은 `-v` 에서만 출력하고, 다른 예외는 프로그램의 오류이므로 traceback 을 그대로 출력합니다.
- 무엇이 예상된 오류인지는 실행 파일마다 넘깁니다. `uju` 는 `EXPECTED_ERRORS` 입니다: 문구를 담아 발생시킨 예외와, 없는 경로나 폴더 자리에 준 파일처럼 운영체제가 준 경로를 거절한 오류입니다. `ujuboard` 는 거기에 `BoardError` 를 더합니다. `ujucluster` 는 `ClusterError` 만 넘기므로, ujucluster 의 명령은 사용자에게 알릴 오류를 `ClusterError` 로 바꿔 발생시킵니다.
- Ctrl-C 로 중단했다고 알리는 것은 진입점 하나입니다. 자식 프로세스는 메시지 없이 끝납니다.
- `ujucluster submit --wait` 처럼 기다리는 명령은, 중단한 것은 기다리기뿐이고 작업은 계속된다고 `[failed]` 줄에 적습니다.

## `--json`

**스크립트가 읽을 것은 `--json` 문서의 키와 종료 코드입니다. 메시지의 문구와 태그 줄은 바뀔 수 있습니다.** 구현은 `uju.cli.output.json_output` 과 `emit_json` 입니다.

- stdout 에는 JSON 문서 하나만 출력합니다. 사람이 읽을 줄은 stderr 로 보냅니다.
- 종료 코드는 `--json` 이 없을 때와 같고, 문서에도 `exit_code` 로 적습니다.
- 문서를 끝까지 만들지 못하면 stdout 을 비우고 stderr 에 오류를 출력합니다.
- 키는 영어 `snake_case`, 없는 값은 `null` 입니다.
- 문서의 맨 앞에 `format_version`(`uju.cli.output.JSON_FORMAT_VERSION`)을 적습니다. 키를 빼거나 뜻을 바꾸면 올리고, 키를 더할 때는 올리지 않습니다.
- 점검 목록의 키는 `items` 입니다(`uju check`, `uju doctor`). 항목은 `name`(점검의 고정 이름), `status`(`ok`, `info`, `warning`, `error`), `message` 와 위치(`file`, `line`, `attribute`)로 되어 있습니다. 스크립트는 `name` 과 `status` 로 고릅니다.
