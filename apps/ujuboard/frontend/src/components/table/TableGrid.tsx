import { type RefObject, useEffect, useMemo } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Filter } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { TablePage, TableRow } from "@/api/types";
import { cellKey } from "@/hooks/queries";
import { isTextInput } from "@/lib/dom";
import { CellEditor } from "./CellEditor";
import { cellText, type Column, columnsOf, isEditable } from "./cells";
import { FilterInput } from "./FilterInput";
import { GridLine, type GridLayout, NUMBER_WIDTH } from "./GridLine";
import { HeaderCell } from "./HeaderCell";
import { TABLE } from "./messages";
import { useCellEdits } from "./useCellEdits";
import { useCellSelection } from "./useCellSelection";
import type { ColumnWidths } from "./useColumnWidths";
import type { TableView } from "./useTableView";

const LINE_HEIGHT = 24;
/** 고른 값이 스크롤 막대에 가리지 않게 두는 여백(px)입니다. */
const SCROLLBAR = 16;

/** 값을 고치는 표입니다. 보이는 행과 열만 그립니다. 열 이름은 위에, 행 번호와 키 열은 왼쪽에 늘 보입니다. */
export function TableGrid({
  name,
  table,
  view,
  widths,
  grid,
}: {
  name: string;
  /** 열과 표 전체의 상태입니다. 행은 `view` 에 있습니다. */
  table: TablePage;
  view: TableView;
  widths: ColumnWidths;
  /** 스크롤하고 포커스를 받는 요소입니다. */
  grid: RefObject<HTMLDivElement | null>;
}) {
  const t = useMessages(TABLE);
  const { keys, values } = useMemo(() => columnsOf(table), [table]);
  const edits = useCellEdits(name, values);

  // ---- 보이는 줄과 열 ----------------------------------------------------------------------------
  const headerHeight = LINE_HEIGHT * (view.filtersShown ? 2 : 1);
  const frozenWidth = keys.reduce((sum, column) => sum + widths.widthOf(column), NUMBER_WIDTH);
  const lines = useVirtualizer({
    count: view.total,
    getScrollElement: () => grid.current,
    estimateSize: () => LINE_HEIGHT,
    paddingStart: headerHeight,
    scrollPaddingStart: headerHeight,
    scrollPaddingEnd: SCROLLBAR,
    overscan: 12,
  });
  const columns = useVirtualizer({
    horizontal: true,
    count: values.length,
    getScrollElement: () => grid.current,
    estimateSize: (i) => widths.widthOf(values[i]),
    paddingStart: frozenWidth,
    scrollPaddingStart: frozenWidth,
    scrollPaddingEnd: SCROLLBAR,
    overscan: 4,
  });
  useEffect(() => columns.measure(), [columns, widths.widths, values, frozenWidth]);

  const visible = lines.getVirtualItems();
  const first = visible[0]?.index ?? 0;
  const last = visible.at(-1)?.index ?? 0;
  const { show, query } = view;
  useEffect(() => show([first, last]), [show, first, last]);

  const layout: GridLayout = {
    keys: keys.map((column) => ({ column, width: widths.widthOf(column) })),
    values: columns
      .getVirtualItems()
      .map(({ index, start, size }) => ({ column: values[index], left: start - frozenWidth, width: size })),
    frozenWidth,
  };

  // ---- 고르기 ------------------------------------------------------------------------------------
  const focusGrid = () => grid.current!.focus({ preventScroll: true });
  const selection = useCellSelection({
    view,
    columns: values,
    edits,
    focusGrid,
    scrollTo: ({ line, col }) => {
      lines.scrollToIndex(line);
      columns.scrollToIndex(col);
    },
  });
  const { select, editor } = selection;

  // 필터나 정렬을 바꾸면 줄마다 다른 행이 보이므로 맨 위로 갑니다.
  useEffect(() => grid.current!.scrollTo({ top: 0 }), [grid, query]);

  const header = (column: Column) => (
    <HeaderCell
      column={column}
      width={widths.widthOf(column)}
      sort={view.sortOf(column)}
      onSort={() => view.cycleSort(column)}
      onResize={(width) => widths.resize(column, width)}
      // 표 전체를 골랐으면 모든 열을 맞춥니다.
      onFit={() => widths.fit(selection.all ? [...keys, ...values] : [column], view.textsOf)}
    />
  );

  const valueCell = (row: TableRow, line: number, column: Column) => {
    const key = cellKey(row.row, column.index);
    const text = edits.textOf(row, column);
    const selected = selection.cell?.line === line && selection.cell.col === column.index;
    const unsaved = view.unsaved.has(key);
    const edited = view.edited.has(key);
    return (
      <div
        title={unsaved ? t.unsavedCell(text) : edited ? t.editedCell(text) : text}
        className={cn(
          "h-full truncate px-2 py-1",
          column.kind !== "text" && "text-right tabular-nums",
          !isEditable(column) && "text-muted-foreground",
          selection.all && "bg-primary/5",
          edited && "bg-warning/20",
          unsaved && "bg-primary/20",
          edits.isPending(row, column) && "italic opacity-70",
          selected && "outline outline-2 -outline-offset-2 outline-primary",
        )}
        onMouseDown={(event) => {
          if (isTextInput(event.target)) return;
          event.preventDefault();
          focusGrid();
          select({ line, col: column.index });
        }}
        onDoubleClick={() => selection.edit({ line, col: column.index })}
      >
        {selected && editor ? <CellEditor {...editor} /> : text}
      </div>
    );
  };

  const width = columns.getTotalSize();
  return (
    <div
      ref={grid}
      tabIndex={0}
      className="min-h-0 flex-1 overflow-auto font-mono text-xs outline-none"
      {...selection.handlers}
    >
      <div className="relative" style={{ width, height: lines.getTotalSize() }}>
        <div className="sticky top-0 z-20 border-b border-border bg-card">
          <GridLine
            layout={layout}
            number={
              <button
                type="button"
                tabIndex={-1}
                aria-label={t.selectAll}
                title={t.selectAllHint}
                className={cn("size-full hover:bg-accent", selection.all && "bg-primary/20")}
                onClick={() => {
                  select(selection.all ? null : "all");
                  focusGrid();
                }}
              />
            }
          >
            {header}
          </GridLine>
          {view.filtersShown && (
            <GridLine
              layout={layout}
              number={
                <div className="flex h-full items-center justify-center text-muted-foreground" title={t.filterHelp}>
                  <Filter className="size-3" />
                </div>
              }
            >
              {(column) => (
                <FilterInput
                  column={column}
                  value={view.filters[column.id] ?? ""}
                  onChange={(condition) => view.setFilter(column, condition)}
                />
              )}
            </GridLine>
          )}
        </div>
        {visible.map(({ index: line, start }) => {
          const row = view.rows.get(line);
          return (
            <div
              key={line}
              className={cn("absolute left-0 border-b border-border/50", line % 2 ? "bg-muted" : "bg-background")}
              style={{ top: start, width, height: LINE_HEIGHT }}
            >
              {row && (
                <GridLine
                  layout={layout}
                  number={
                    <div className={cn("px-2 py-1 text-right text-muted-foreground", selection.all && "bg-primary/10")}>
                      {row.row + 1}
                    </div>
                  }
                >
                  {(column) =>
                    column.kind === "key" ? (
                      <div className="truncate px-2 py-1 text-muted-foreground">{cellText(row, column)}</div>
                    ) : (
                      valueCell(row, line, column)
                    )
                  }
                </GridLine>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}
