import { defineConfig } from "vite";
import path from "node:path";
import { uiPlugins } from "@uju/board-ui/vite";

export default defineConfig({
  // 자산의 주소를 상대 경로로 적습니다. 리버스 프록시의 하위 경로에 배포해도 서버가 <base href> 만 바꾸면 동작합니다.
  base: "./",
  plugins: uiPlugins({ pyproject: path.resolve(import.meta.dirname, "../pyproject.toml") }),
  resolve: {
    alias: {
      "@": path.resolve(import.meta.dirname, "src"),
    },
    // 번들에 react 가 두 벌 들어가면 훅이 실패합니다.
    dedupe: ["react", "react-dom"],
  },
  // 개발 서버는 API 요청을 보드 서버의 기본 주소로 보냅니다.
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8050", changeOrigin: true },
    },
  },
  build: {
    // 화면 파일을 Python 패키지 안에 두어 wheel 에 넣습니다.
    outDir: path.resolve(import.meta.dirname, "../src/ujuboard/static"),
    emptyOutDir: true,
    chunkSizeWarningLimit: 1500,
    // 큰 라이브러리를 따로 묶습니다. 묶음에는 그 라이브러리의 의존도 들어가므로 react 의 우선순위가 가장 높아야 합니다.
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: "react", test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/, priority: 3 },
            { name: "echarts", test: /node_modules[\\/](echarts|zrender)[\\/]/, priority: 2 },
            { name: "forcegraph", test: /node_modules[\\/]react-force-graph-2d[\\/]/, priority: 1 },
          ],
        },
      },
    },
  },
});
