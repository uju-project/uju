import { useSyncExternalStore } from "react";

/**
 * 좁은 화면(휴대폰)의 기준입니다. 사이드바가 서랍으로 바뀌는 폭입니다.
 *
 * Tailwind 의 `max-md:` 와 `md:` 가 쓰는 조건을 그대로 적습니다. 단위가 rem 이라 브라우저의 기본 글자 크기를 바꾼
 * 사용자에게도 CSS 와 같은 폭에서 바뀝니다.
 */
export const NARROW_QUERY = "(width < 48rem)";
export const WIDE_QUERY = "(width >= 48rem)";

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
