import type { MouseEvent } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { startResize } from "@uju/board-ui/resize";
import { type Column, isEditable } from "./cells";
import { TABLE } from "./messages";
import { DRAG_RANGE } from "./useColumnWidths";

/** 열의 이름입니다. 누르면 정렬합니다. 오른쪽 경계를 끌면 폭을 바꾸고, 두 번 누르면 내용에 맞춥니다. */
export function HeaderCell({
  column,
  width,
  sort,
  onSort,
  onResize,
  onFit,
}: {
  column: Column;
  width: number;
  sort: "ascending" | "descending" | null;
  onSort: () => void;
  onResize: (width: number) => void;
  onFit: () => void;
}) {
  const t = useMessages(TABLE);
  const Arrow = sort === "descending" ? ArrowDown : ArrowUp;
  const onMouseDown = (event: MouseEvent) =>
    startResize(event, { axis: "x", from: width, ...DRAG_RANGE }, onResize);
  return (
    <div className="relative h-full">
      <button
        type="button"
        tabIndex={-1}
        title={t.columnHint(column.name, t.kinds[column.kind])}
        className={cn(
          "flex size-full items-center gap-0.5 px-2 font-semibold hover:bg-accent/60",
          !isEditable(column) && "text-muted-foreground",
          // 값과 같은 쪽에 맞춥니다.
          column.kind !== "key" && column.kind !== "text" && "flex-row-reverse",
        )}
        onClick={onSort}
      >
        <span className="truncate">{column.name}</span>
        {sort && <Arrow className="size-3 shrink-0 text-primary" aria-label={t[sort]} />}
      </button>
      <div
        role="separator"
        aria-orientation="vertical"
        title={t.resizeHint}
        className="absolute -right-1 top-0 z-10 h-full w-2 cursor-col-resize hover:bg-primary/40"
        onMouseDown={onMouseDown}
        onDoubleClick={onFit}
      />
    </div>
  );
}
