# 저장소 도구

배포하지 않는 유지보수 스크립트입니다. 저장소 루트에서 `uv run python tools/<하위폴더>/<script>.py` 로 실행합니다. 인자는
`--help` 에 있습니다.

## `tools/repo/`: 저장소 운영

| 도구 | 하는 일 |
| :--- | :--- |
| `build_frontend.py` | 두 앱의 프런트엔드를 빌드하고 `dist/static-boards.zip` 으로 묶습니다 |
| `unpack_static.py` | 그 zip 으로 두 앱의 `static/` 을 바꿉니다. npm 이 없는 컴퓨터에서 씁니다 |
| `check_doc_names.py` | 문서에 적힌 모듈과 함수의 이름이 코드에 있는지 검사합니다 |
| `suggest_bump.py` | 마지막 릴리스 뒤의 커밋으로 다음 버전을 제안합니다 |
| `tag_releases.py` | 릴리스 커밋에 태그를 답니다. GitHub Actions 가 실행합니다 |
| `sync_skills.py` | `.agents/skills` 의 스킬마다 `.claude/skills` 에 안내 파일을 만듭니다. 스킬의 머리말을 고친 뒤 실행합니다 |

`check_doc_names.py` 와 문서의 링크 검사(`doclinks.py`)는 pytest 에도 들어 있습니다.

### 프런트엔드

ujuboard 와 ujucluster 는 공유 폴더 `web/board-ui` 를 함께 씁니다. 그래서 `build_frontend.py` 와 `unpack_static.py` 는 언제나
두 앱을 함께 바꿉니다. 개발 중에 한 앱만 빌드하려면 `npm run build --workspace apps/<app>/frontend` 를 실행합니다.

zip 에는 앱마다 폴더(`ujuboard/`, `ujucluster/`)가 하나씩 있고 그 안에 `static/` 의 내용이 있습니다. 형식은 `static_zip.py`
에 있습니다. 앱이 하나라도 빠졌거나 다른 폴더가 있는 zip 은 아무것도 지우지 않고 거절합니다.

### 릴리스

`suggest_bump.py` 는 릴리스 직전에 `main` 에서 실행합니다. 패키지마다 마지막 태그 `<패키지>/v<버전>` 뒤의 커밋을 읽어 다음
버전과 실행할 명령을 출력합니다. 판정 규칙은 스킬 `release` 에 있습니다. 번호를 직접 바꾸지는 않습니다.

## `tools/diag/`: 엔진 진단

모델 하나의 IR(`uju.ir`)과 커널(`uju.compiler`)을 살펴보는 도구입니다. 작업 폴더(`-C`)에는 그 모델의 `uju.toml` 이 있어야
합니다. 출력의 뜻은 각 모듈의 docstring 에 있습니다.

| 도구 | 하는 일 |
| :--- | :--- |
| `ir_census.py` | 모델이 쓰는 문법과, 문법에 없는 코드, 타입을 정하지 못한 식을 셉니다 |
| `ir_values.py` | 실제 계약에서 해석기의 값이 모델을 파이썬으로 실행한 값과 바이트까지 같은지 확인합니다 |
| `compiler_fills.py` | 커널이 배열을 0 으로 채우는 곳을 셉니다 |
| `compiler_profile.py` | 계약 하나를 계산하는 시간을 레인 폭마다, 정의마다 잽니다. `--host` 면 호스트의 시간을 잽니다 |

```powershell
uv run python tools/diag/ir_values.py -C <작업 폴더> --target <이름> --prepared
uv run python tools/diag/compiler_profile.py -C <작업 폴더> --product <상품> --scenarios 100 --lanes 1,4,8
```

실패한 계약 하나를 파이썬으로 다시 계산해 원인을 찾는 일은 `uju inspect policy` 로 합니다. 엔진의 값이 파이썬으로 실행한 값과
같은지는 테스트(`apps/uju/tests/test_run_matches_python.py`, `test_run_term_model.py`)가 확인합니다. 새 모델로 확인하려면 그
파일에 테스트를 더합니다.
