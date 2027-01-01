import type { MouseEvent as ReactMouseEvent } from "react";

interface Resize {
  /** 끄는 방향입니다. `x` 는 가로, `y` 는 세로입니다. */
  axis: "x" | "y";
  /** 끌기 시작할 때의 크기입니다. */
  from: number;
  min: number;
  max: number;
  /** 마우스가 1px 움직일 때 바뀌는 크기입니다. 왼쪽이나 위로 끌 때 커지는 패널은 -1 입니다. */
  scale?: number;
}

/**
 * 경계를 끌어 크기를 바꿉니다. 경계의 `onMouseDown` 에서 부르면 마우스를 놓을 때까지 새 크기를 `onResize` 에 넘깁니다.
 *
 * 크기의 단위(px, %)와 저장은 호출부가 정합니다.
 */
export function startResize(
  event: ReactMouseEvent,
  { axis, from, min, max, scale = 1 }: Resize,
  onResize: (size: number) => void,
) {
  event.preventDefault();
  const position = (at: MouseEvent | ReactMouseEvent) => (axis === "x" ? at.clientX : at.clientY);
  const start = position(event);
  const onMove = (move: MouseEvent) =>
    onResize(Math.max(min, Math.min(max, from + (position(move) - start) * scale)));
  const onUp = () => {
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    document.body.style.cursor = "";
  };
  document.body.style.cursor = axis === "x" ? "col-resize" : "row-resize";
  window.addEventListener("mousemove", onMove);
  window.addEventListener("mouseup", onUp);
}
