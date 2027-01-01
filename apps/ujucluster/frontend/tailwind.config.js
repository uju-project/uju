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
  theme: {
    extend: {
      // 보드보다 한 화면에 보이는 정보가 적어 글자를 한 단계 크게 씁니다.
      fontSize: {
        "2xs": ["11px", { lineHeight: "14px" }],
        meta: ["12px", { lineHeight: "17px" }],
        ui: ["14px", { lineHeight: "20px" }],
      },
    },
  },
};
