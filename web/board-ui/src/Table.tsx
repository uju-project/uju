import type { HTMLAttributes, ReactNode, TdHTMLAttributes, ThHTMLAttributes } from "react";
import clsx from "clsx";

/**
 * 표입니다. 머리글은 흐린 작은 글자이고 줄 사이에는 옅은 선 하나만 둡니다. 세로선과 머리의 채움은 없습니다.
 * 넘치면 가로로 스크롤합니다. 숫자 열은 `Th`·`Td` 에 `num` 을 줍니다.
 */
export function Table({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div className="focus-room overflow-x-auto">
      <table className={clsx("w-full border-collapse text-sm", className)}>{children}</table>
    </div>
  );
}

const CELL = "px-3 first:pl-0 last:pr-0";

export function Th({ num, className, ...rest }: ThHTMLAttributes<HTMLTableCellElement> & { num?: boolean }) {
  return (
    <th
      className={clsx(
        CELL,
        "whitespace-nowrap border-b pb-2 text-xs font-medium text-ink-muted",
        num ? "text-right" : "text-left",
        className,
      )}
      {...rest}
    />
  );
}

export function Tr({ className, ...rest }: HTMLAttributes<HTMLTableRowElement>) {
  return <tr className={clsx("border-b border-hairline/70 last:border-0", className)} {...rest} />;
}

export function Td({ num, className, ...rest }: TdHTMLAttributes<HTMLTableCellElement> & { num?: boolean }) {
  return (
    <td
      className={clsx(CELL, "py-2.5 align-top", num && "whitespace-nowrap text-right tabular-nums", className)}
      {...rest}
    />
  );
}
