import { useCallback, useState } from "react";
import { readText, writeText } from "./storage";

/** 사이드바를 접었는지입니다. 앱이 정한 저장 키에 `collapsed`·`open` 으로 둡니다. */
export function useStoredCollapsed(key: string) {
  const [collapsed, setCollapsed] = useState(() => readText(key) === "collapsed");
  const set = useCallback(
    (next: boolean) => {
      setCollapsed(next);
      writeText(key, next ? "collapsed" : "open");
    },
    [key],
  );
  return [collapsed, set] as const;
}
