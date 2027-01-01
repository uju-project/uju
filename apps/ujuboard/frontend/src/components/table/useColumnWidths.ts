import { type RefObject, useState } from "react";
import { readJson, writeJson } from "@uju/board-ui/storage";
import type { Column } from "./cells";

/** 처음 폭(px)입니다. */
const KEY_WIDTH = 96;
const VALUE_WIDTH = 112;

/** 끌어서 바꿀 수 있는 폭과, 내용에 맞출 때의 폭의 범위(px)입니다. */
export const DRAG_RANGE = { min: 36, max: 800 };
const FIT_RANGE = { min: 48, max: 480 };

/** 좌우 여백과 정렬 화살표의 폭(px)입니다. */
const PADDING = 18;
const SORT_ARROW = 14;

/** 바꾼 폭을 표마다 브라우저에 기억합니다. `{표 이름: {열의 id: 폭}}` 입니다. */
const STORAGE_KEY = "ujuboard.tableWidths";
type Widths = Record<string, number>;

/** 표의 열 폭입니다. `grid` 는 글자의 폭을 잴 글꼴이 있는 요소입니다. */
export function useColumnWidths(table: string, grid: RefObject<HTMLElement | null>) {
  const [widths, setWidths] = useState<Widths>(() => readJson<Record<string, Widths>>(STORAGE_KEY, {})[table] ?? {});
  const change = (changed: Widths) => {
    const next = { ...widths, ...changed };
    setWidths(next);
    writeJson(STORAGE_KEY, { ...readJson(STORAGE_KEY, {}), [table]: next });
  };
  return {
    widths,
    widthOf: ({ id, kind }: Column) => widths[id] ?? (kind === "key" ? KEY_WIDTH : VALUE_WIDTH),
    resize: ({ id }: Column, width: number) => change({ [id]: width }),
    /** 열의 이름과 받은 값이 모두 보이는 폭으로 맞춥니다. */
    fit: (columns: Column[], textsOf: (column: Column) => string[]) => {
      const measure = textMeasurer(getComputedStyle(grid.current!));
      const fitted = (column: Column) => {
        const widest = Math.max(measure(column.name) + SORT_ARROW, ...textsOf(column).map(measure));
        return Math.max(FIT_RANGE.min, Math.min(FIT_RANGE.max, Math.ceil(widest + PADDING)));
      };
      change(Object.fromEntries(columns.map((column) => [column.id, fitted(column)])));
    },
  };
}

function textMeasurer({ fontSize, fontFamily }: CSSStyleDeclaration): (text: string) => number {
  const context = document.createElement("canvas").getContext("2d")!;
  context.font = `600 ${fontSize} ${fontFamily}`;
  return (text) => context.measureText(text).width;
}

export type ColumnWidths = ReturnType<typeof useColumnWidths>;
