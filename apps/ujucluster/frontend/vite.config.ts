import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";
import { createRequire } from "node:module";
import { licenseNotice } from "@uju/board-ui/license-notice";

// Tailwind 는 import 하지 않지만 기본 스타일을 CSS 에 써넣으므로 고지에 넣습니다.
const tailwind = path.dirname(createRequire(import.meta.url).resolve("tailwindcss/package.json"));

export default defineConfig({
  // 자산의 주소를 상대 경로로 적습니다. 리버스 프록시의 하위 경로에 배포해도 서버가 <base href> 만 바꾸면 동작합니다.
  base: "./",
  plugins: [react(), licenseNotice({ pyproject: path.resolve(import.meta.dirname, "../pyproject.toml"), extra: [tailwind] })],
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "src"),
    },
    // 번들에 react 가 두 벌 들어가면 훅이 실패합니다.
    dedupe: ["react", "react-dom"],
  },
  server: {
    port: 5175,
    proxy: {
      "/api": { target: "http://127.0.0.1:8640", changeOrigin: true },
    },
  },
  build: {
    outDir: path.resolve(import.meta.dirname, "../src/ujucluster/static"),
    emptyOutDir: true,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [{ name: "react", test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/, priority: 1 }],
        },
      },
    },
  },
});
