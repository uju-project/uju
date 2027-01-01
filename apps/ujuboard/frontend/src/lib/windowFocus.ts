/**
 * 사용자가 이 창으로 돌아올 때마다 `onFocus` 를 부릅니다. TanStack Query 의 `focusManager` 에 등록합니다(`main.tsx`).
 *
 * 기본 동작은 탭이 다시 보일 때(`visibilitychange`)만 알립니다. 나란히 연 두 창은 모두 보이는 상태여서 창을 옮겨도 이
 * 이벤트가 나지 않으므로 창의 `focus` 이벤트도 듣습니다.
 */
export function listenWindowFocus(
  onFocus: () => void,
  target: Pick<EventTarget, "addEventListener" | "removeEventListener"> = window,
): () => void {
  const listener = () => onFocus();
  const events = ["visibilitychange", "focus"];
  events.forEach((event) => target.addEventListener(event, listener));
  return () => events.forEach((event) => target.removeEventListener(event, listener));
}
