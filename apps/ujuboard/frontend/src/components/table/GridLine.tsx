import type { ReactNode } from "react";
import type { Column } from "./cells";

/** 줄마다 같은 열의 배치입니다. 행 번호와 키 열은 늘 그리고, 값 열은 보이는 것만 그립니다. */
export interface GridLayout {
  keys: { column: Column; width: number }[];
  /** `left` 는 키 열의 오른쪽 끝에서 잰 위치입니다. */
  values: { column: Column; left: number; width: number }[];
  /** 행 번호와 키 열의 폭입니다. */
  frozenWidth: number;
}

/** 행 번호의 폭(px)입니다. */
export const NUMBER_WIDTH = 56;

/** 표의 한 줄입니다. 행 번호(`number`)와 키 열은 가로로 스크롤해도 왼쪽에 보입니다. */
export function GridLine({
  layout: { keys, values, frozenWidth },
  number,
  children,
}: {
  layout: GridLayout;
  number: ReactNode;
  children: (column: Column) => ReactNode;
}) {
  return (
    <div className="flex h-6 bg-inherit">
      <div className="sticky left-0 z-10 flex bg-inherit" style={{ width: frozenWidth }}>
        <div className="shrink-0 border-r border-border" style={{ width: NUMBER_WIDTH }}>
          {number}
        </div>
        {keys.map(({ column, width }) => (
          <div key={column.id} className="shrink-0" style={{ width }}>
            {children(column)}
          </div>
        ))}
      </div>
      <div className="relative">
        {values.map(({ column, left, width }) => (
          <div key={column.id} className="absolute h-6" style={{ left, width }}>
            {children(column)}
          </div>
        ))}
      </div>
    </div>
  );
}
