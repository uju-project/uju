import { useSyncExternalStore } from "react";
import { readJson, writeJson } from "@uju/board-ui/storage";

/**
 * 이 브라우저에 저장하는 설정 한 묶음입니다. 여러 컴포넌트가 같은 값을 읽고, 한 곳에서 바꾸면 모두 다시 그립니다.
 *
 * 저장한 값에는 없는 필드나 모르는 값이 있을 수 있으므로 `restore` 가 지금 코드가 아는 값으로 맞춥니다. 저장하는 필드의
 * 뜻을 바꾸면 `key` 끝의 번호를 올립니다. 이전 번호의 값은 읽지 않습니다.
 */
export function stored<T extends object>(key: string, restore: (saved: Partial<T>) => T) {
  let current = restore(Object(readJson(key, null)));
  const listeners = new Set<() => void>();
  const subscribe = (listener: () => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  };
  return {
    use: (): T => useSyncExternalStore(subscribe, () => current),
    set(changes: Partial<T>) {
      current = { ...current, ...changes };
      writeJson(key, current);
      for (const listener of listeners) listener();
    },
  };
}
