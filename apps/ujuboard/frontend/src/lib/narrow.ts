import { useSyncExternalStore } from "react";

/** 좁은 화면(휴대폰)의 기준입니다. Tailwind 의 `md` 보다 좁은 화면이고, 이 폭에서는 사이드바가 본문을 덮습니다. */
const NARROW = window.matchMedia("(max-width: 767px)");

export function isNarrow(): boolean {
  return NARROW.matches;
}

function subscribe(onChange: () => void): () => void {
  NARROW.addEventListener("change", onChange);
  return () => NARROW.removeEventListener("change", onChange);
}

/** 좁은 화면인지입니다. 창의 폭이 바뀌면 컴포넌트를 다시 그립니다. */
export function useNarrow(): boolean {
  return useSyncExternalStore(subscribe, isNarrow);
}
