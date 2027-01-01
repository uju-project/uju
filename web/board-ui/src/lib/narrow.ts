import { useSyncExternalStore } from "react";

/** 좁은 화면(휴대폰)의 기준입니다. 사이드바가 서랍으로 바뀌는 폭이고 Tailwind 의 `md` 아래와 같습니다. */
export const NARROW_QUERY = "(max-width: 767.98px)";

/** 지금 창이 좁은 화면인지 반환합니다. */
export function isNarrow(): boolean {
  return typeof window !== "undefined" && window.matchMedia?.(NARROW_QUERY).matches === true;
}

function subscribe(onChange: () => void): () => void {
  const query = typeof window !== "undefined" ? window.matchMedia?.(NARROW_QUERY) : undefined;
  query?.addEventListener("change", onChange);
  return () => query?.removeEventListener("change", onChange);
}

/** 좁은 화면인지입니다. 창 폭이 기준을 넘나들면 이 훅을 쓴 컴포넌트를 다시 그립니다. */
export function useNarrow(): boolean {
  return useSyncExternalStore(subscribe, isNarrow, () => false);
}
