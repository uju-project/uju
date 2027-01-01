import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { initLang, initTheme } from "@uju/board-ui";
import App from "./App";
import { ToastProvider } from "./components/Toast";
import "@uju/board-ui/fonts.css";
import "./index.css";

// index.html 도 같은 키로 테마를 읽습니다.
initTheme("ujucluster.theme");
initLang("ujucluster.lang");

const client = new QueryClient({ defaultOptions: { queries: { retry: 1 } } });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <ToastProvider>
        <App />
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);
