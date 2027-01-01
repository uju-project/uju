// 두 앱이 함께 쓰는 Tailwind 설정입니다. 색은 src/tokens.css 의 변수를 읽습니다. 앱의 tailwind.config.js 가 presets 로
// 불러오고, content 는 앱이 정합니다.

const color = (name) => `hsl(var(--${name}))`;

/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: [],
  theme: {
    extend: {
      colors: {
        background: color("background"),
        foreground: color("foreground"),
        sidebar: color("sidebar"),
        card: color("card"),
        popover: color("popover"),
        secondary: color("secondary"),
        muted: { DEFAULT: color("muted"), foreground: color("muted-foreground") },
        accent: color("accent"),
        border: color("border"),
        input: color("input"),
        ring: color("ring"),
        primary: { DEFAULT: color("primary"), foreground: color("primary-foreground") },
        success: color("success"),
        warning: color("warning"),
        destructive: { DEFAULT: color("destructive"), foreground: color("destructive-foreground") },
        uses: color("uses"),
        usedby: color("usedby"),
      },
      fontSize: {
        // 본문의 글자입니다. ujucluster 는 제 설정에서 한 단계 크게 씁니다.
        "2xs": ["10px", { lineHeight: "14px" }],
        meta: ["11px", { lineHeight: "16px" }],
        ui: ["13px", { lineHeight: "18px" }],
        // 사이드바, 메뉴, 설정 창의 글자입니다. 두 앱에서 같은 크기로 보이도록 앱이 바꾸지 않습니다.
        shell: ["14px", { lineHeight: "20px" }],
        "shell-sm": ["12px", { lineHeight: "17px" }],
      },
      boxShadow: {
        // 창과 메뉴의 그림자입니다. 첫 값은 1px 경계선입니다.
        float: "0 0 0 1px hsl(var(--border)), 0 8px 28px -6px rgb(0 0 0 / 0.18), 0 2px 6px -2px rgb(0 0 0 / 0.08)",
      },
      borderRadius: {
        lg: "var(--radius)",
        md: "calc(var(--radius) - 2px)",
        sm: "calc(var(--radius) - 4px)",
      },
      fontFamily: {
        sans: [
          ...["Pretendard Variable", "Pretendard", "Segoe UI Variable Text", "Segoe UI", "Malgun Gothic"],
          ...["system-ui", "-apple-system", "sans-serif"],
        ],
        mono: [
          ...["Cascadia Mono", "Cascadia Code", "Consolas", "SF Mono", "Menlo", "Monaco"],
          // 위 글꼴에는 한글이 없습니다.
          ...["Malgun Gothic", "Apple SD Gothic Neo", "Noto Sans KR", "monospace"],
        ],
      },
    },
  },
  plugins: [],
};
