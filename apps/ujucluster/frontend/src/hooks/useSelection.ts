import { useRef, useState } from "react";

/** 목록에서 여러 항목을 고른 상태입니다. `keys` 는 지금 보이는 항목의 키이고, 범위는 이 순서로 고릅니다. */
export function useSelection<K>(keys: K[]) {
  const [picked, setPicked] = useState<ReadonlySet<K>>(new Set());
  const anchor = useRef<K | null>(null);
  return {
    picked,
    /** 범위의 시작을 이 항목으로 정합니다. */
    anchorAt(key: K) {
      anchor.current = key;
    },
    toggle(key: K) {
      anchor.current = key;
      const next = new Set(picked);
      if (!next.delete(key)) next.add(key);
      setPicked(next);
    },
    /**
     * 범위의 시작부터 이 항목까지 고릅니다. 시작이 보이지 않으면 `from` 부터입니다. `keep` 이면 고른 항목을 남깁니다.
     */
    pickTo(key: K, { from = key, keep = false } = {}) {
      if (anchor.current === null || !keys.includes(anchor.current)) anchor.current = from;
      const [first, last] = [keys.indexOf(anchor.current), keys.indexOf(key)].sort((a, b) => a - b);
      setPicked(new Set([...(keep ? picked : []), ...keys.slice(first, last + 1)]));
    },
    pick: (chosen: K[]) => setPicked(new Set(chosen)),
    clear: () => setPicked(new Set()),
  };
}

export type Selection<K> = ReturnType<typeof useSelection<K>>;
