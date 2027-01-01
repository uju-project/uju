// 화면의 테마입니다. `<html>` 의 `dark` 클래스로 정하고, tokens.css 의 색이 그 클래스를 따릅니다.
//
// 고른 테마는 앱이 정한 키로 브라우저에 저장합니다. 앱의 index.html 에 있는 스크립트가 React 보다 먼저 같은 키를 읽어
// 클래스를 정하므로 첫 화면이 깜박이지 않습니다.
import { useEffect, useState, useSyncExternalStore } from "react";
import { readText, writeText } from "./storage";

export type ThemeMode = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

/** 고른 테마와 바꾸는 함수입니다. 테마를 문서에 적용하므로 앱에서 한 번만 부릅니다. */
export function useThemeMode(storageKey: string) {
  const [mode, setMode] = useState<ThemeMode>(() => {
    const saved = readText(storageKey);
    return saved === "light" || saved === "dark" ? saved : "system";
  });
  useEffect(() => {
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const dark = mode === "dark" || (mode === "system" && system.matches);
      document.documentElement.classList.toggle("dark", dark);
      // 스크롤바와 폼 컨트롤의 색입니다.
      document.documentElement.style.colorScheme = dark ? "dark" : "light";
    };
    apply();
    system.addEventListener("change", apply);
    return () => system.removeEventListener("change", apply);
  }, [mode]);
  const choose = (next: ThemeMode) => {
    setMode(next);
    writeText(storageKey, next);
  };
  return [mode, choose] as const;
}

/** 지금 보이는 테마입니다. 캔버스, 차트, 코드 강조처럼 CSS 변수를 읽지 못하는 부품이 색을 고를 때 씁니다. */
export function useResolvedTheme(): ResolvedTheme {
  return useSyncExternalStore(watchTheme, () =>
    document.documentElement.classList.contains("dark") ? "dark" : "light",
  );
}

function watchTheme(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributeFilter: ["class"] });
  return () => observer.disconnect();
}
