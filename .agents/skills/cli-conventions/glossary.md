# CLI 메시지의 영어 문체와 용어

세 실행 파일이 출력하는 메시지, 도움말, 예외 문구, 서버가 화면으로 보내는 문구에 적용합니다. 새 메시지를 쓰거나
고칠 때 같은 뜻에 같은 낱말을 쓰도록 이 표에서 찾습니다. 표에 없는 개념을 처음 옮기면 이 표에 더합니다.

## 문체

- **완전한 문장으로 쓰고 마침표로 끝냅니다.** 오류에 적을 내용은 루트 `AGENTS.md` 「문장 쓰기」와 같습니다.
- **대시(—)를 쓰지 않습니다.** 이유와 예외는 `;`, `:`, 새 문장으로 잇습니다. 나열은 가운뎃점 대신 `, ` 로 적습니다.
- **고치는 방법은 다음 줄에 `  → ` 로 시작해 적습니다**(`"...\n  → Run `uju build` again."`).
- **코드와 값은 백틱으로 감쌉니다.** 명령, 옵션, 설정 키, 파일 이름이 해당합니다. 굵게 표시(`**`)는 쓰지 않습니다.
- **수에 맞는 단수·복수형은 `uju.plural.counted(n, "file")` 로 만듭니다.** 동사까지 맞춰야 하면 두 형태를 줍니다
  (`counted(n, "file needs", "files need")`).

## 문구를 코드가 읽는 곳

메시지 문구는 계약이 아니지만 아래는 다른 코드가 같은 문구를 읽습니다. 한쪽을 바꾸면 다른 쪽도 바꿉니다.

| 문구 | 쓰는 곳 | 읽는 곳 |
| :--- | :--- | :--- |
| `While computing: NAME` | 실행 오류의 문맥 줄 | `uju/run/policytrace.py` |
| 첫 `;` 앞부분 | `uju/tables/codes.py` 의 `GRID_MONTH_MISSING` | `uju/tables/messages.py` |
| `progress: N/M shards done` | `uju run` 의 진행 줄 | `ujucluster/agent/attempt.py` |
| 실패 단계 `Read code`·`Compute` | `ujuboard/runtime/problems.py` | ujuboard 프런트엔드 `lib/messages.ts` 의 `STAGE_KO` |

## 용어 — uju, ujuboard

| 한국어 | 영어 |
| :--- | :--- |
| 계약 | policy |
| 상품 | product |
| 표 | table |
| 시나리오 | scenario |
| 작업 폴더 · 모델 폴더 · 빌드 폴더 | work folder · model folder · build folder |
| 발행 | publish |
| 산출물 | output |
| 기록 변수 | recorded variable |
| 샤드 | shard |
| 구간 | range |
| 평가 시점 | valuation date |
| 정의 · 프로퍼티 · 시간 메서드 | definition · property · time method |
| 레인 | lane |
| 지문 | fingerprint |
| 실행 입력 | run inputs |
| 워커 | worker |

## 용어 — ujucluster

| 한국어 | 영어 |
| :--- | :--- |
| 조정자 | coordinator |
| 노드 · 에이전트 | node · agent |
| 작업 · 태스크 | job · task |
| 자격 증명 | credential |
| 드레인 | drain |
