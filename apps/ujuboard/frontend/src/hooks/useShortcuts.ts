import { useEffect } from "react";
import { isTextInput } from "@/lib/dom";
import { READONLY } from "@/lib/readonly";
import { useLayoutStore } from "@/store/useLayoutStore";

/** 상단 검색창의 id 입니다. */
export const SEARCH_INPUT_ID = "variable-search";

function focusSearch() {
  const input = document.getElementById(SEARCH_INPUT_ID) as HTMLInputElement | null;
  input?.focus();
  input?.select();
}

/** `Alt` 와 함께 누르는 키입니다. 키의 위치(`event.code`)로 찾으므로 한글 입력 중에도 동작합니다. */
function altShortcuts(): Record<string, () => void> {
  const { openSide, toggleDock, toggleMaximized, toggleCodeWrap } = useLayoutStore.getState();
  const everywhere = {
    Digit1: () => openSide("variables"),
    KeyS: focusSearch,
    KeyJ: () => toggleDock("bottom"),
    KeyL: () => toggleDock("right"),
    KeyM: () => toggleMaximized("center"),
    KeyZ: toggleCodeWrap,
  };
  if (READONLY) return everywhere;
  return { ...everywhere, Digit2: () => openSide("run"), Digit3: () => openSide("tables") };
}

/** 화면 전체의 단축키입니다. 검색은 `/` 로도 엽니다. */
export function useShortcuts() {
  useEffect(() => {
    const shortcuts = altShortcuts();
    const onKey = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey) return;
      const slash = event.key === "/" && !event.altKey && !isTextInput(event.target);
      const run = slash ? focusSearch : event.altKey ? shortcuts[event.code] : undefined;
      if (!run) return;
      event.preventDefault();
      run();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
