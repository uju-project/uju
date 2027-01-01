import { type ReactNode, useEffect, useMemo, useRef } from "react";
import { useMessages } from "@uju/board-ui";
import type { TablePage } from "@/api/types";
import {
  useLastTableChange,
  usePendingEdits,
  useRedoTable,
  useSaveTable,
  useTable,
  useUndoTable,
  useVariableTables,
} from "@/hooks/queries";
import { isTextInput } from "@/lib/dom";
import { useBoardStore, useVariable } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";
import { columnsOf } from "./cells";
import { TABLE } from "./messages";
import { TableGrid } from "./TableGrid";
import { TableNotice } from "./TableNotice";
import { TableToolbar } from "./TableToolbar";
import { useColumnWidths } from "./useColumnWidths";
import { useTableView } from "./useTableView";

/**
 * 가운데 패널의 표 탭입니다. 사이드바에서 고른 표의 값을 보고 고칩니다.
 *
 * 고친 값은 「저장」을 눌러야 이 PC 의 사용자 폴더에 쓰고, 「계산」은 저장한 표만 읽습니다. 원본 파일은 「원본에
 * 반영」을 누를 때만 바뀝니다. 고른 표가 없으면 지금 변수가 읽는 첫 표를 엽니다.
 */
export function TablePanel() {
  const t = useMessages(TABLE);
  const opened = useBoardStore((state) => state.table);
  const { data: used } = useVariableTables(useVariable());
  const openSide = useLayoutStore((state) => state.openSide);
  const first = used?.[0]?.name;
  useEffect(() => {
    if (!opened && first) useBoardStore.setState({ table: first });
  }, [opened, first]);

  if (opened) return <OpenedTable key={opened} name={opened} />;
  return (
    <Hint>
      <button type="button" className="text-primary hover:underline" onClick={() => openSide("tables")}>
        {t.pickTable}
      </button>
    </Hint>
  );
}

function Hint({ children }: { children: ReactNode }) {
  return <div className="flex h-full items-center justify-center p-6 text-center text-ink-muted">{children}</div>;
}

function OpenedTable({ name }: { name: string }) {
  const t = useMessages(TABLE);
  const { data: table, error } = useTable(name);
  if (table) return <TableEditor name={name} table={table} />;
  return <Hint>{error ? error.message : t.readingTable}</Hint>;
}

function TableEditor({ name, table }: { name: string; table: TablePage }) {
  const grid = useRef<HTMLDivElement>(null);
  const view = useTableView(name);
  const widths = useColumnWidths(name, grid);
  const lastChange = useLastTableChange(name);
  const unsaved = usePendingEdits(name).size > 0 || table.unsaved;

  const save = useSaveTable();
  const saveTable = () => {
    // 표는 포커스를 받으면 고치던 값을 보냅니다. 저장은 그다음 요청입니다.
    grid.current!.focus({ preventScroll: true });
    save.mutate({ name });
  };
  useTableShortcuts(name, saveTable);

  const columns = useMemo(() => columnsOf(table), [table]);
  return (
    <div className="flex h-full min-h-0 flex-col">
      <TableToolbar
        table={{ ...table, unsaved }}
        saving={save.isPending}
        onSave={saveTable}
        filtersShown={view.filtersShown}
        onToggleFilters={view.toggleFilters}
        onFit={() => widths.fit([...columns.keys, ...columns.values], view.textsOf)}
      />
      <TableNotice table={table} shown={view.filtered ? view.total : null} error={view.error} change={lastChange} />
      <TableGrid name={name} table={table} view={view} widths={widths} grid={grid} />
    </div>
  );
}

/** 표 탭의 단축키입니다. Ctrl+S 는 저장하고, 입력칸 밖의 Ctrl+Z 와 Ctrl+Y 는 수정을 되돌리고 다시 합니다. */
function useTableShortcuts(name: string, save: () => void) {
  const undo = useUndoTable();
  const redo = useRedoTable();
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!(event.ctrlKey || event.metaKey) || event.altKey) return;
      // 되묻는 창이 떠 있는 동안에는 그 뒤의 표를 바꾸지 않습니다.
      if (document.querySelector("dialog[open]")) return;
      const key = event.key.toLowerCase();
      if (key === "s") save();
      else if (isTextInput(event.target)) return;
      else if (key === "y" || (key === "z" && event.shiftKey)) redo.mutate({ name });
      else if (key === "z") undo.mutate({ name });
      else return;
      event.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
}
