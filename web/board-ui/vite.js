// 두 앱의 vite 설정이 함께 쓰는 플러그인 묶음입니다.
import path from "node:path";
import { createRequire } from "node:module";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { licenseNotice } from "./license-notice.js";

const require = createRequire(import.meta.url);
const packageDir = (name) => path.dirname(require.resolve(`${name}/package.json`));

/**
 * React, Tailwind, 라이선스 고지입니다. `pyproject` 는 앱의 `pyproject.toml` 의 경로입니다.
 *
 * Tailwind 와 Pretendard 는 모듈로 import 하지 않지만 결과물에 들어갑니다. Tailwind 는 기본 스타일을 CSS 에 써넣고,
 * Pretendard 는 글꼴 파일이 함께 담깁니다. 그래서 두 패키지를 고지에 직접 넣습니다.
 */
export function uiPlugins({ pyproject }) {
  return [
    react(),
    tailwindcss(),
    licenseNotice({ pyproject, extra: [packageDir("tailwindcss"), packageDir("pretendard")] }),
  ];
}
