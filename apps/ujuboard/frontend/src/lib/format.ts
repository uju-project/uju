import type { Cell } from "@/api/types";

const COUNT = new Intl.NumberFormat("en-US");
const DECIMAL = new Intl.NumberFormat("en-US", { minimumFractionDigits: 6, maximumFractionDigits: 6 });

/** 개수를 천 단위로 끊어 적습니다. */
export const formatCount = (count: number) => COUNT.format(count);

/** 계산한 값 하나입니다. 실수 타입의 값은 1 이어도 `1.000000` 으로 적습니다. */
export function formatCell(value: Cell, integer: boolean): string {
  if (value === null) return "";
  if (typeof value !== "number") return String(value);
  return (integer ? COUNT : DECIMAL).format(value);
}
