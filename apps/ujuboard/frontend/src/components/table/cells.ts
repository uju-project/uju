import type { Cell, ColumnKind, TablePage, TableRow } from "@/api/types";

/** 표 탭의 열 하나입니다. */
export interface Column {
  /** 서버가 정렬과 필터에 쓰는 이름입니다. `k0` 은 첫 키 열이고 `v2` 는 셋째 값 열입니다. */
  id: string;
  /** 키 열이나 값 열 사이에서의 위치입니다. */
  index: number;
  name: string;
  /** 키 열은 고칠 수 없습니다. */
  kind: ColumnKind | "key";
}

export function columnsOf({ keys, columns }: TablePage): { keys: Column[]; values: Column[] } {
  return {
    keys: keys.map((name, index) => ({ id: `k${index}`, index, name, kind: "key" })),
    values: columns.map(({ name, kind }, index) => ({ id: `v${index}`, index, name, kind })),
  };
}

export const isNumeric = ({ kind }: Column) => kind === "integer" || kind === "number";
export const isEditable = (column: Column) => isNumeric(column) || column.kind === "text";

/** 값을 적은 글자입니다. 고칠 값이 그대로 보이도록 숫자를 반올림하지 않습니다. 값이 없으면 빈 글자입니다. */
export function cellText(row: TableRow, { kind, index }: Column): string {
  const value: Cell = kind === "key" ? row.keys[index] : row.values[index];
  return String(value ?? "");
}

/** 엑셀에서 복사한 글입니다. 줄은 줄바꿈으로, 한 줄의 값은 탭으로 나뉩니다. */
export function pastedCells(text: string): string[][] {
  const lines = text.replace(/\r\n?/g, "\n").replace(/\n$/, "").split("\n");
  return lines.map((line) => line.split("\t"));
}
