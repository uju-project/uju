import type { KeyboardEvent } from "react";

/** 고른 값에서 옮겨 갈 줄 수와 열 수입니다. */
export type Step = readonly [lines: number, columns: number];

/**
 * 값 하나를 고치는 입력칸입니다. 포커스를 잃으면 값을 정합니다.
 *
 * Enter 와 Tab 은 값을 정하고 다음 값으로 옮깁니다. Esc 는 취소합니다.
 */
export function CellEditor({
  text,
  onChange,
  onCommit,
  onStep,
  onCancel,
}: {
  text: string;
  onChange: (text: string) => void;
  onCommit: () => void;
  /** 값을 정하고 `step` 만큼 옮깁니다. */
  onStep: (step: Step) => void;
  onCancel: () => void;
}) {
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.nativeEvent.isComposing) return;
    const back = event.shiftKey ? -1 : 1;
    if (event.key === "Enter") onStep([back, 0]);
    else if (event.key === "Tab") onStep([0, back]);
    else if (event.key === "Escape") onCancel();
    else return;
    event.preventDefault();
  };
  return (
    <input
      autoFocus
      value={text}
      className="absolute inset-0 bg-background px-2 outline outline-2 -outline-offset-2 outline-primary"
      onChange={(event) => onChange(event.target.value)}
      onBlur={onCommit}
      onKeyDown={onKeyDown}
    />
  );
}
