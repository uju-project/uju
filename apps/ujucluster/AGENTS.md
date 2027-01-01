# ujucluster 에이전트 가이드

`apps/ujucluster` 에만 해당하는 규칙입니다. 사용법은 [README.md](README.md) 에 있습니다.

## 경계

- **`uju` 는 ujucluster 를 모릅니다.** 방향은 ujucluster → uju 하나이고, 구간 나누기는 `uju.run.slices` 를 씁니다.
- **조정자는 사용자의 UNC 를 읽지 않습니다.** 작업 폴더를 읽는 일(`plan`·`merge`)은 노드에서 사용자 신원으로 실행합니다.
- **상태를 바꾸는 SQL 은 `coordinator` 패키지에만 있습니다.** 라우트와 명령줄은 요청을 옮기기만 합니다. 읽기와 쓰기는 모두 `Store.tx()` 안에서 합니다.
  작업의 상태는 태스크의 상태에서 계산하므로 태스크를 바꾼 뒤 `progress.advance` 를 부릅니다.
- **HPC Pack 은 `coordinator.hpcpack` 에서만 부르고 다른 모듈은 `HpcPack` 프로토콜만 압니다.** 스크립트에 값을 이어 붙이지 않고 환경 변수의 JSON 으로 넘깁니다.
- **조정자와 에이전트의 메시지 모양은 같은 버전끼리만 맞춥니다.** 버전이 다른 노드에는 배정하지 않으므로 이전 모양을 받는 분기를 두지 않습니다.
  DB 에 남은 이전 모양의 `plan` 결과는 받지 않고 `resubmit --force` 를 안내합니다(`progress.Plan`).
- 상태 DB 스키마를 바꾸면 `coordinator.store.SCHEMA_VERSION` 을 올립니다.

## 보안

- **에이전트가 실행하는 명령은 `agent.commands` 의 고정 템플릿뿐입니다.** 명령행이나 실행 파일 경로를 HTTP 로 받지 않습니다. 태스크 종류를 늘리면
  템플릿, 값 검사, `tests/test_commands.py` 를 함께 고칩니다.
- **비밀번호 원문을 디스크·DB·로그·명령행 인자에 두지 않습니다.** 조정자는 노드 공개 키로 암호화한 값만 저장합니다. 복호화하는 코드는 `agent.keys` 에만
  있고, 조정자가 쓰는 `crypto` 에는 암호화만 있습니다.
- 에이전트 API 의 노드 이름은 인증한 컴퓨터 계정에서만 얻습니다(`server.auth.node_name_of`).
- `audit` 테이블은 추가만 합니다.
- **조정자는 계정을 스스로 확인하지 않습니다.** nginx 가 넘긴 `X-Remote-User` 를 `proxy_key_header` 비밀값이 맞을 때만 믿고, 루프백에만 묶으며,
  uvicorn `proxy_headers` 를 끕니다. 이 제한을 풀거나 로그인·TLS 를 조정자에 다시 넣지 않습니다. 확인을 건너뛰는 것은 `[coordinator] dev = true` 뿐입니다.
- GET·HEAD 가 아닌 요청은 `X-Ujucluster-Request` 헤더가 있어야 받습니다. 빼면 다른 사이트 페이지가 Kerberos 로 작업을 취소할 수 있습니다.
- `auth = "header"`·`key_provider = "file"`·`logon_type = "none"` 은 개발·테스트 전용입니다.
- 웹 화면에는 사용자·노드가 보낸 문자열을 JSX 텍스트로만 넣습니다. `dangerouslySetInnerHTML` 을 쓰지 않습니다.

## 용어

조정자 앞에서 로그인을 맡는 서비스는 「authentication service」라고 적습니다. nginx 설치와 서비스 등록은 하는 일(「nginx 를 설치할 때」,
「Windows 서비스로 등록해」)로 적습니다.

## 웹 화면

- 틀·색은 보드 앱과 같고 `web/board-ui` 를 씁니다([web/board-ui/AGENTS.md](../../web/board-ui/AGENTS.md)). 색 값을 이 앱에서 다시 정하지 않고,
  새 색은 `tokens.css` 의 `:root`·`.dark` 에 함께 정합니다. 본문이 14px 라 글자 크기 단계(`tailwind.config.js`)만 이 앱의 것입니다.
- 사람마다 정하는 것(테마, 언어, 자격 증명)은 설정 창에 둡니다.
- 화면 문장은 한국어·영어 두 벌입니다. 조정자가 만든 오류·설명 문장은 영어이고 번역하지 않습니다.

## 테스트

- Windows 전용 코드(`agent/winlaunch.py`, `agent.keys.NCryptKey`)는 가짜 Win32 로 호출 순서만 확인합니다. 고치면 실제 노드에서 README
  「Not yet verified on real nodes」 항목을 다시 확인해야 한다고 사용자에게 알립니다.
- 조정자의 규칙은 `tests/fakecluster.py` 의 `Cluster` 로 하트비트를 직접 보내 확인합니다. 시계도 테스트가 움직이므로 기다리지 않습니다.
