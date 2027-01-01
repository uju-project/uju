import { useMemo, useRef, useState } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { ArrowDown, ArrowUp } from "lucide-react";
import { cx } from "@uju/board-ui";
import type { Cell, ValueTable } from "@/api/types";
import { formatCell } from "@/lib/format";

const ROW_HEIGHT = 24;

/** 시점과 축 번호의 열입니다. 값의 열보다 좁게 둡니다. */
const INDEX_COLUMN = /^(t|dim_\d+)$/;

interface Sort {
  column: number;
  descending: boolean;
}

/** 읽기만 하는 표입니다. 열 이름을 누르면 그 열로 정렬합니다. 보이는 행만 그립니다. */
export function DataTable({ table, className }: { table: ValueTable; className?: string }) {
  const { columns, rows } = table;
  const scroller = useRef<HTMLDivElement>(null);
  const [sort, setSort] = useState<Sort | null>(null);
  const sorted = useMemo(() => (sort ? [...rows].sort(comparing(sort)) : rows), [rows, sort]);
  const virtualizer = useVirtualizer({
    count: sorted.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => ROW_HEIGHT,
    overscan: 16,
  });

  const gridTemplateColumns = columns
    .map(({ name }) => (INDEX_COLUMN.test(name) ? "minmax(56px, 0.5fr)" : "minmax(120px, 1fr)"))
    .join(" ");
  const Arrow = sort?.descending ? ArrowDown : ArrowUp;
  return (
    <div ref={scroller} className={cx("overflow-auto text-xs", className)}>
      {/* 열이 많으면 열 폭의 합만큼 넓어져, 머리와 행의 바탕이 가로로 스크롤해도 이어집니다. */}
      <div className="w-max min-w-full">
        <div className="sticky top-0 z-10 grid border-b bg-surface" style={{ gridTemplateColumns }}>
          {columns.map(({ name }, column) => (
            <button
              key={column}
              type="button"
              title={name}
              className={cx(
                "flex h-8 min-w-0 items-center justify-end gap-1 px-3",
                "font-medium text-ink-muted hover:bg-tray hover:text-ink",
              )}
              onClick={() => setSort({ column, descending: sort?.column === column && !sort.descending })}
            >
              <span className="truncate">{name}</span>
              {sort?.column === column && <Arrow className="size-3 shrink-0" />}
            </button>
          ))}
        </div>
        <div className="relative" style={{ height: virtualizer.getTotalSize() }}>
          {virtualizer.getVirtualItems().map(({ index, start }) => (
            <div
              key={index}
              className="absolute inset-x-0 top-0 grid border-b border-hairline/60"
              style={{ gridTemplateColumns, height: ROW_HEIGHT, transform: `translateY(${start}px)` }}
            >
              {columns.map(({ integer }, column) => {
                const text = formatCell(sorted[index][column], integer);
                return (
                  <div key={column} title={text} className="truncate px-3 py-1 text-right tabular-nums">
                    {text}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** 한 열로 행을 비교합니다. 값이 없는 행은 차례와 관계없이 뒤에 둡니다. */
function comparing({ column, descending }: Sort) {
  return (left: Cell[], right: Cell[]) => {
    const [a, b] = [left[column], right[column]];
    if (a === null || b === null) return Number(a === null) - Number(b === null);
    const order = a < b ? -1 : a > b ? 1 : 0;
    return descending ? -order : order;
  };
}
