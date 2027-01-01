/**
 * 목록에서 누른 키로 옮겨 갈 위치입니다. 이동하는 키가 아니면 null 입니다.
 *
 * 선택이 없으면(`current` 가 -1) 아래로 가는 키는 첫 항목을, 위로 가는 키는 마지막 항목을 고릅니다.
 */
export function nextPosition(key: string, current: number, count: number, page: number): number | null {
  const last = count - 1;
  if (count === 0) return null;
  if (key === "Home") return 0;
  if (key === "End") return last;
  const steps: Record<string, number> = { ArrowDown: 1, ArrowUp: -1, PageDown: page, PageUp: -page };
  const step = steps[key];
  if (step === undefined) return null;
  if (current < 0) return step > 0 ? 0 : last;
  return Math.max(0, Math.min(last, current + step));
}
