// 화면 테마(시스템·라이트·다크)입니다.
//
// 선택 값은 브라우저 저장소에 두고, 저장 키는 앱이 정해 initTheme 에 넘깁니다. 앱은 화면을 그리기 전에 initTheme 을
// 한 번 부릅니다. 적용은 <html> 의 `dark` 클래스 하나로 하고 styles.css 의 색 변수가 그 클래스를 따릅니다.
//
// 첫 화면이 깜박이지 않도록 각 앱 index.html 의 인라인 스크립트가 React 보다 먼저 같은 키를 읽어 클래스를 붙입니다.
import { useSyncExternalStore } from "react";

export type ThemeMode = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const DARK_QUERY = "(prefers-color-scheme: dark)";

let mode: ThemeMode = "system";
let resolved: ResolvedTheme = "light";
let storageKey = "";
const listeners = new Set<() => void>();

function systemPrefersDark(): boolean {
  return window.matchMedia?.(DARK_QUERY).matches === true;
}

/** 고른 값과 시스템 설정으로 실제 테마를 정해 <html> 에 적용합니다. */
function apply() {
  resolved = mode === "system" ? (systemPrefersDark() ? "dark" : "light") : mode;
  document.documentElement.classList.toggle("dark", resolved === "dark");
  for (const listener of listeners) listener();
}

function readMode(key: string): ThemeMode {
  try {
    const saved = localStorage.getItem(key);
    return saved === "light" || saved === "dark" ? saved : "system";
  } catch {
    return "system";
  }
}

/** 저장된 테마를 읽어 적용하고, 시스템 설정이 바뀌면 따라가게 합니다. 앱이 화면을 그리기 전에 한 번 부릅니다. */
export function initTheme(key: string) {
  storageKey = key;
  mode = readMode(key);
  apply();
  window.matchMedia?.(DARK_QUERY).addEventListener("change", apply);
}

/** 테마를 바꾸고 저장합니다. */
export function setThemeMode(next: ThemeMode) {
  mode = next;
  try {
    localStorage.setItem(storageKey, next);
  } catch {
    // 저장하지 못하면 이번 방문에만 유지합니다.
  }
  apply();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** 고른 테마입니다(시스템·라이트·다크). */
export function useThemeMode(): ThemeMode {
  return useSyncExternalStore(subscribe, () => mode);
}

/** 지금 적용된 테마입니다. 차트·캔버스·코드 강조처럼 CSS 변수를 읽지 못하는 부품이 씁니다. */
export function useResolvedTheme(): ResolvedTheme {
  return useSyncExternalStore(subscribe, () => resolved);
}
