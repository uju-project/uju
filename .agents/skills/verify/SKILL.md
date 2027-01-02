---
name: verify
description: >-
  바꾼 것을 실제로 실행해 확인하는 절차입니다. `apps/`, `web/board-ui`, `examples`, `site` 의 코드를 고친 뒤 커밋하기 전에, 그리고
  「확인해 주세요」·「돌려 보세요」 같은 요청을 받았을 때 읽습니다. 앱을 띄우는 명령과 화면을 검사하는 스크립트가 있습니다.
---

# 바꾼 것을 실행해 확인하기

테스트가 통과해도 이 확인은 따로 합니다. **바뀐 것에 해당하는 절만** 실행합니다. 임시 파일은 저장소 밖(`$W`, 예: `/tmp/verify`)에 둡니다.
명령은 저장소 루트에서 실행합니다.

확인한 것과 확인하지 못한 것을 PR 본문의 「테스트」 절에 적습니다. 이 절차의 명령이 틀렸으면 이 파일을 고칩니다.

## 준비

```bash
W=/tmp/verify; mkdir -p "$W/uc"
R="uv run --no-sync --project $PWD"
uv sync
npm ci && npm run build --workspaces --if-present  # 화면을 볼 때만. 빌드하지 않으면 이전 화면이 보입니다
```

## uju 엔진과 CLI

예제를 복사해 README 의 명령을 차례로 실행합니다. 저장소 안에서 실행하면 `data/` 와 `out/` 이 생깁니다.

```bash
cp -r examples/term-life "$W/term"
(cd "$W/term" && $R python make_data.py && $R uju check && $R uju run)   # 마지막 줄이 `[done] 3 policies, 0 failed`
```

- 배열·난수·`def` 함수에 닿는 변경은 `examples/worst-of-note` 로도 실행합니다.
- **계산 경로를 바꿨으면 값을 비교합니다.** `git worktree add "$W/base" origin/main` 의 uju 로 같은 입력을 실행하고
  `uju compare --rtol 0 <새 결과> <기준 결과>` 로 봅니다.
- CLI 를 바꿨으면 그 명령을 정상 입력과 틀린 입력으로 한 번씩 실행하고 메시지와 종료 코드를 봅니다.

## 화면

앱을 띄운 뒤 스크립트를 실행합니다. 스크립트는 메뉴마다 넓은 폭과 폰 폭에서 콘솔 오류, 실패한 요청, 가로 넘침을 찾습니다.

| 앱 | 띄우기 | 스크립트 인자 |
| :--- | :--- | :--- |
| ujuboard | `$W/term` 에서 `$R ujuboard --port 8310` | `--desktop` (편집기 모양이라 폰 폭을 보지 않습니다) |
| ujucluster | `$W/uc` 에 아래 설정을 두고 `$R ujucluster serve` (8640) | `--user 'DEV\alice'` |

```bash
node .agents/skills/verify/screens.cjs http://127.0.0.1:8310 "$W/shots" --desktop   # 문제가 있으면 종료 코드 1
```

```toml
# $W/uc/ujucluster.toml. W 를 바꿨으면 db 경로도 바꿉니다
format_version = 1
[coordinator]
db = '/tmp/verify/uc/coordinator.db'
admins = ['DEV\alice']
require_unc = false
dev = true
```

- **스크립트가 통과해도 스크린샷을 직접 봅니다.** 바꾼 화면은 라이트와 다크, 한국어와 영어를 함께 봅니다.
- 스크립트는 메뉴만 누릅니다. 바꾼 버튼이나 입력은 Playwright 로 직접 조작해 확인합니다. ujuboard 는 「계산」을 눌러 값까지 봅니다.
- 홈페이지(`site/`)를 바꿨으면 빌드한 폴더를 `python -m http.server` 로 열어 봅니다.
- 확인이 끝나면 띄운 서버를 종료합니다.

## 여기서 확인할 수 없는 것

클라우드 세션은 Linux 입니다. 아래를 바꿨으면 「확인하지 못함」으로 적습니다.

- 경로, 자식 프로세스, 인코딩, 파일 잠금: CI 의 Windows 와 macOS 테스트 결과를 봅니다.
- 운영체제와 프로세서에 따라 값이 같은지: CI 의 `values` 작업이 예제의 결과를 비교합니다.
- ujucluster 에이전트의 Windows 로그온과 HPC Pack: 실제 노드에서만 확인됩니다. 앱 README 「Not yet verified on real nodes」 에 있습니다.
- 실제 모델의 값: uju 를 쓰는 저장소가 uju 의 버전을 올릴 때 확인합니다.
