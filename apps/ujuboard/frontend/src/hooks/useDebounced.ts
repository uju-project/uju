import { useEffect, useState } from "react";

/** `delay` 밀리초 동안 바뀌지 않은 값을 반환합니다. 입력이 끝난 뒤에 서버에 요청할 때 씁니다. */
export function useDebounced<T>(value: T, delay: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}
