import { useEffect, useRef } from "react";

interface JobKeys {
  /** 상세 패널을 닫거나 고른 줄을 풉니다. */
  onEscape: () => void;
  /** 목록에서 열린 작업의 위나 아래에 있는 작업을 엽니다. 그 작업이 없으면 `undefined` 입니다. */
  onUp?: () => void;
  onDown?: () => void;
  /** 보이는 작업을 모두 고릅니다(Ctrl+A). */
  onSelectAll: () => void;
}

/**
 * 작업 화면 전체에서 듣는 키입니다. 목록의 줄에 포커스가 있을 때의 키는 `JobsTable` 이 먼저 처리합니다.
 *
 * 입력칸과 메뉴에서 누른 키는 듣지 않습니다. 상세 패널의 본문에서는 화살표와 Ctrl+A 로 본문을 스크롤하고 고를 수 있게
 * Esc 만 듣습니다.
 */
export function useJobKeys(keys: JobKeys) {
  const latest = useRef(keys);
  latest.current = keys;
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const { onEscape, onUp, onDown, onSelectAll } = latest.current;
      if (event.defaultPrevented || document.querySelector("dialog[open]")) return;
      const target = event.target as Element;
      if (target.closest?.("input, textarea, select, [role=menu]")) return;
      if (event.key === "Escape") return onEscape();
      if (target.closest?.("[data-panel-body]")) return;
      if (event.shiftKey || event.altKey) return;
      const control = event.ctrlKey || event.metaKey;
      const actions: Record<string, (() => void) | undefined> = control
        ? { a: onSelectAll, A: onSelectAll }
        : { ArrowUp: onUp, ArrowDown: onDown };
      const action = actions[event.key];
      if (!action) return;
      event.preventDefault();
      action();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
}
