# 공유 프런트엔드

`web/board-ui`(ujuboard 와 ujucluster 가 import)를 고칠 때의 규칙입니다.
화면 모양(색, 글자, 반경, 사이드바 치수, 쓰지 않을 모양)은 루트 [`DESIGN.md`](../../DESIGN.md) 에 있습니다.

- 두 앱이 모두 쓰는 컴포넌트, 함수, 토큰, Tailwind 설정만 여기에 둡니다. 한 앱만 쓰게 되면 그 앱으로 옮깁니다.
- 앱이 import 하는 파일은 `package.json` 의 `exports` 에 키를 둡니다. 파일을 옮길 때는 키를 그대로 두고 경로만 고칩니다.
- **공유 코드는 앱의 스토어, API 클라이언트, 이름을 import 하지 않습니다.** 데이터는 props 로, 동작은 콜백으로 받습니다.
  localStorage 의 키도 앱이 인자로 넘깁니다(`useThemeMode(storageKey)`, `initLang(key)`).
- CSS 변수를 읽지 못하는 캔버스, 차트, 코드 강조만 앱에 색 값을 두고 `useResolvedTheme()` 으로 라이트와 다크를 고릅니다.
- **색, 글꼴, 반경의 값을 바꾸면 `DESIGN.md` 를 함께 고칩니다.**
- 두 앱의 `tailwind.config.js` 는 `content` 에 이 폴더를 적어야 합니다. 빠지면 빌드는 통과하지만 이 폴더만 쓰는 클래스가 CSS 에
  없습니다.
- React 는 peer 의존입니다. 두 앱의 `vite.config.ts` 는 `resolve.dedupe` 로 React 를 하나만 번들에 넣습니다. 둘이 들어가면 훅이
  실행 중에 실패합니다.
- Tailwind 설정에 글자 크기 이름을 더하면 `src/lib/cn.ts` 에도 더합니다. 빠지면 tailwind-merge 가 그 클래스를 글자색으로 읽고
  지웁니다.
- 화면 문장은 한국어와 영어로 적습니다(`src/lib/i18n.ts`). 사전은 쓰는 모듈 옆에 두고, JSX 에 문장을 바로 적지 않습니다.
  서버가 만든 문장과 모델의 이름은 화면이 바꾸지 않습니다.
- 계정 이름은 보이기만 합니다. 이름에 따라 기능을 막거나 열지 않습니다.
- **두 앱의 `vite.config.ts` 는 `licenseNotice()` 플러그인을 둡니다.** 번들에 들어간 npm 패키지의 라이선스 고지를 빌드 결과의
  `THIRD-PARTY-LICENSES.txt` 로 써서 wheel 에 넣습니다. wheel 에는 `node_modules` 가 없으므로 이 파일이 고지의 전부입니다. 앱의
  `pyproject.toml` 의 `license` 에 없는 라이선스의 패키지가 번들에 들어오면 빌드가 멈춥니다. 그때는 `license` 에 더합니다.
