import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { initLang, initTheme } from "@uju/board-ui";
import App from "./App";
import { listenWindowFocus } from "./lib/windowFocus";
import "@uju/board-ui/fonts.css";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 5 * 60 * 1000, retry: 1 } },
});

// 창으로 돌아오면 `useModel` 이 다른 창의 계산을 다시 읽습니다.
focusManager.setEventListener(listenWindowFocus);

// 저장한 테마와 화면 언어를 화면을 그리기 전에 읽습니다. index.html 도 같은 키로 테마를 읽습니다.
initTheme("ujuboard.theme");
initLang("ujuboard.lang");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
