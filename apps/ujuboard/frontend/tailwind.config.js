import boardUiPreset from "@uju/board-ui/tailwind-preset";

/** @type {import('tailwindcss').Config} */
export default {
  presets: [boardUiPreset],
  content: {
    // 경로를 명령을 실행한 폴더가 아니라 이 파일에서 찾습니다.
    relative: true,
    // 공유 폴더가 빠지면 공유 컴포넌트만 쓰는 클래스가 CSS 에 들어가지 않습니다.
    files: ["./index.html", "./src/**/*.{ts,tsx}", "../../../web/board-ui/src/**/*.{ts,tsx}"],
  },
};
