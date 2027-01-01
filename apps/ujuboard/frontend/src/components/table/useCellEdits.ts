import type { CellEdit, TableRow } from "@/api/types";
import { cellKey, useEditTable, usePendingEdits } from "@/hooks/queries";
import { cellText, type Column, isEditable } from "./cells";

/** 표의 값을 읽고 고칩니다. 서버가 답하기 전에도 고친 값을 보입니다. `columns` 는 값 열입니다. */
export function useCellEdits(table: string, columns: Column[]) {
  const { mutate } = useEditTable();
  const pending = usePendingEdits(table);
  const isPending = (row: TableRow, { index }: Column) => pending.has(cellKey(row.row, index));
  const textOf = (row: TableRow, column: Column) =>
    pending.get(cellKey(row.row, column.index)) ?? cellText(row, column);

  /** `row` 의 `first` 번째 값부터 오른쪽으로 `texts` 를 넣는 수정입니다. 고칠 수 없는 열과 그대로인 값은 뺍니다. */
  const editsOf = (row: TableRow, first: number, texts: string[]): CellEdit[] =>
    columns
      .slice(first, first + texts.length)
      .map((column, i) => ({ column, value: texts[i] }))
      .filter(({ column, value }) => isEditable(column) && value !== textOf(row, column))
      .map(({ column, value }) => ({ row: row.row, col: column.index, value }));

  const send = (edits: CellEdit[]) => {
    if (edits.length > 0) mutate({ name: table, edits });
  };
  return { textOf, isPending, editsOf, send };
}

export type CellEdits = ReturnType<typeof useCellEdits>;
