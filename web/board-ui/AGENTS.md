# 공유 프런트엔드

`web/board-ui`(ujuboard 와 ujucluster 가 `@uju/board-ui` 로 import)를 고칠 때의 규칙입니다.
화면 모양(색, 글자, 모서리, 사이드바 치수, 쓰지 않을 모양)은 루트 [`DESIGN.md`](../../DESIGN.md) 에 있습니다.

- 두 앱이 모두 쓰는 부품, 함수, 값만 여기에 둡니다. 한 앱만 쓰게 되면 그 앱으로 옮깁니다.
- 앱은 `@uju/board-ui` 한 곳에서 이름으로 가져옵니다. 새 파일은 `src/index.ts` 에 더합니다.
- **공유 코드는 앱의 스토어, API 클라이언트, 이름을 import 하지 않습니다.** 데이터는 props 로, 동작은 콜백으로 받습니다.
  localStorage 의 키도 앱이 인자로 넘깁니다(`initTheme(key)`, `initLang(key)`, `AppShell` 의 `collapsedKey`).
- 색, 글자 크기, 모서리, 그림자의 값은 `src/styles.css` 한 곳에 있습니다(Tailwind 4 의 `@theme`). 앱의 `index.css` 는
  `tailwindcss` 와 `@uju/board-ui/styles.css` 를 차례로 import 하고, 그 앱에만 있는 것을 더합니다.
  **값을 바꾸면 `DESIGN.md` 의 머리를 함께 고칩니다.**
- 컨트롤의 모양은 `src/controls/styles.ts` 의 상수(`CONTROL`, `INPUT`, `MENU` 등)입니다. 앱이 제 컨트롤을 만들 때도 이 상수를
  씁니다.
- `cx` 는 클래스 이름을 잇기만 합니다. 같은 속성의 클래스를 둘 넘기면 뒤의 것이 이긴다고 볼 수 없으므로, 부품의 높이·글자
  크기·여백을 `className` 으로 덮어쓰지 않습니다. 다른 모양이 필요하면 부품에 갈래를 더합니다.
- CSS 변수를 읽지 못하는 캔버스와 차트만 앱에 색 값을 두고 `useResolvedTheme()` 으로 라이트와 다크를 고릅니다.
- 두 앱의 `vite.config.ts` 는 `@uju/board-ui/vite` 의 `uiPlugins({ pyproject })` 를 씁니다. React, Tailwind, 라이선스 고지가
  들어 있습니다. React 는 peer 의존이고, 앱의 설정이 `resolve.dedupe` 로 React 를 하나만 번들에 넣습니다. 둘이 들어가면 훅이
  실행 중에 실패합니다.
- 화면 문장은 한국어와 영어로 적습니다(`src/lib/i18n.ts`). 사전은 쓰는 모듈 옆에 두고, JSX 에 문장을 바로 적지 않습니다.
  서버가 만든 문장과 모델의 이름은 화면이 바꾸지 않습니다.
- 계정 이름은 보이기만 합니다. 이름에 따라 기능을 막거나 열지 않습니다.
- **라이선스 고지.** 번들에 들어간 npm 패키지와 함께 담는 글꼴(Pretendard)의 고지를 빌드 결과의
  `THIRD-PARTY-LICENSES.txt` 로 써서 wheel 에 넣습니다. wheel 에는 `node_modules` 가 없으므로 이 파일이 고지의 전부입니다. 앱의
  `pyproject.toml` 의 `license` 에 없는 라이선스의 패키지가 번들에 들어오면 빌드가 멈춥니다. 그때는 `license` 에 더합니다.
