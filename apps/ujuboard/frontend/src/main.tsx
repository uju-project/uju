import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { initLang } from "@uju/board-ui/i18n";
import App from "./App";
import { listenWindowFocus } from "./lib/windowFocus";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 5 * 60 * 1000, retry: 1 } },
});

// 창으로 돌아오면 `useModel` 이 다른 창의 계산을 다시 읽습니다.
focusManager.setEventListener(listenWindowFocus);

// 저장한 화면 언어를 화면을 그리기 전에 읽습니다.
initLang("ujuboard.lang");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
