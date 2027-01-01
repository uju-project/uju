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
