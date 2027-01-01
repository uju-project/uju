import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";

/** 표입니다. 화면보다 넓으면 가로로 스크롤합니다. */
export function Table({ headers, children }: { headers: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-border bg-card">
      <table className="w-full border-collapse text-ui">
        <thead className="bg-muted/60 text-left text-meta text-muted-foreground">
          <tr>
            {headers.map((header, index) => (
              <th key={index} className="whitespace-nowrap border-b border-border px-4 py-2.5 font-medium">
                {header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Row({ children }: { children: ReactNode }) {
  return <tr className="border-b border-border last:border-b-0">{children}</tr>;
}

/** 표의 셀입니다. `wrap` 이면 긴 글을 여러 줄로 적습니다. */
export function Cell({ children, wrap = false }: { children: ReactNode; wrap?: boolean }) {
  return (
    <td
      className={cn(
        "px-4 py-2 align-top",
        wrap ? "min-w-[12rem] whitespace-pre-wrap break-words" : "whitespace-nowrap",
      )}
    >
      {children}
    </td>
  );
}
