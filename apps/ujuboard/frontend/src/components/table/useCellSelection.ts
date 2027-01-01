import { type ClipboardEvent, type FocusEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import type { TableRow } from "@/api/types";
import { isTextInput } from "@/lib/dom";
import type { Step } from "./CellEditor";
import { type Column, isEditable, pastedCells } from "./cells";
import type { CellEdits } from "./useCellEdits";
import type { TableView } from "./useTableView";

/** 고른 값입니다. `line` 은 화면의 줄이고 `col` 은 값 열의 위치입니다. */
export interface CellPosition {
  line: number;
  col: number;
}

/** 고치고 있는 값입니다. 화면의 줄은 정렬하면 다른 행이 되므로 행을 둡니다. */
interface Draft {
  row: TableRow;
  col: number;
  text: string;
}

const STEPS: Record<string, Step> = {
  ArrowUp: [-1, 0],
  ArrowDown: [1, 0],
  ArrowLeft: [0, -1],
  ArrowRight: [0, 1],
  PageUp: [-20, 0],
  PageDown: [20, 0],
};

const clamp = (value: number, count: number) => Math.max(0, Math.min(count - 1, value));

/**
 * 고른 값과 그 값을 고치는 상태입니다. 표가 받은 키와 붙여넣기도 처리합니다.
 *
 * 엑셀처럼 화살표로 옮기고, Enter 나 글자로 고치기 시작하고, 고른 값부터 여러 값을 붙여 넣습니다.
 */
export function useCellSelection({
  view,
  columns,
  edits,
  focusGrid,
  scrollTo,
}: {
  view: TableView;
  /** 값 열입니다. */
  columns: Column[];
  edits: CellEdits;
  focusGrid: () => void;
  scrollTo: (cell: CellPosition) => void;
}) {
  const { textOf, editsOf, send } = edits;
  const [selection, setSelection] = useState<CellPosition | "all" | null>(null);
  const cell = selection === "all" ? null : selection;
  // 필터나 정렬을 바꾸면 줄마다 다른 행이 보입니다.
  useEffect(() => setSelection(null), [view.query]);

  // 입력칸은 화면 밖으로 스크롤하면 사라지므로 고치던 글자를 여기에 둡니다. 다시 스크롤하면 이어서 고치고, 표가
  // 포커스를 받으면 보냅니다. 클릭 한 번에 포커스를 잃는 이벤트와 받는 이벤트가 함께 오므로, 렌더링을 기다리지 않는
  // `latest` 를 읽어 한 번만 보냅니다.
  const [draft, setDraft] = useState<Draft | null>(null);
  const latest = useRef<Draft | null>(null);
  const change = (next: Draft | null) => {
    latest.current = next;
    setDraft(next);
  };
  const commit = () => {
    const done = latest.current;
    change(null);
    if (done) send(editsOf(done.row, done.col, [done.text]));
  };

  const select = (next: CellPosition | "all" | null) => {
    commit();
    setSelection(next);
  };
  const move = (from: CellPosition, [down, right]: Step) => {
    const next = { line: clamp(from.line + down, view.total), col: clamp(from.col + right, columns.length) };
    setSelection(next);
    scrollTo(next);
  };

  /** 고치기 시작합니다. `text` 를 생략하면 지금 값에서 시작합니다. */
  const edit = ({ line, col }: CellPosition, text?: string) => {
    const row = view.rows.get(line);
    if (!row || !isEditable(columns[col])) return;
    change({ row, col, text: text ?? textOf(row, columns[col]) });
    scrollTo({ line, col });
  };

  const onFocus = (event: FocusEvent) => {
    if (event.target === event.currentTarget) commit();
  };

  const onKeyDown = (event: KeyboardEvent) => {
    if (isTextInput(event.target)) return;
    const control = event.ctrlKey || event.metaKey;
    const step = event.key === "Tab" ? ([0, event.shiftKey ? -1 : 1] as const) : STEPS[event.key];
    if (control && event.key.toLowerCase() === "a") select("all");
    else if (!cell) return;
    else if (step) move(cell, step);
    else if (event.key === "Enter" || event.key === "F2") edit(cell);
    else if (event.key.length === 1 && !control && !event.altKey) edit(cell, event.key);
    else return;
    event.preventDefault();
  };

  const onPaste = (event: ClipboardEvent) => {
    if (!cell || isTextInput(event.target)) return;
    event.preventDefault();
    // 필터를 쓰는 표에서는 보이는 줄에 차례로 넣습니다. 표를 벗어난 값과 아직 받지 않은 줄의 값은 버립니다.
    const lines = pastedCells(event.clipboardData.getData("text/plain"));
    send(
      lines.flatMap((texts, i) => {
        const row = view.rows.get(cell.line + i);
        return row ? editsOf(row, cell.col, texts) : [];
      }),
    );
  };

  const onCopy = (event: ClipboardEvent) => {
    const row = cell && view.rows.get(cell.line);
    if (!row || isTextInput(event.target)) return;
    event.preventDefault();
    event.clipboardData.setData("text/plain", textOf(row, columns[cell.col]));
  };

  return {
    cell,
    /** 표 전체를 골랐는지입니다. */
    all: selection === "all",
    select,
    edit,
    /** 고른 값의 입력칸입니다. 고치지 않으면 null 입니다. */
    editor: draft && {
      text: draft.text,
      onChange: (text: string) => change({ ...draft, text }),
      onCommit: commit,
      onStep: (step: Step) => {
        commit();
        move(cell!, step);
        focusGrid();
      },
      onCancel: () => {
        change(null);
        focusGrid();
      },
    },
    handlers: { onFocus, onKeyDown, onPaste, onCopy },
  };
}
