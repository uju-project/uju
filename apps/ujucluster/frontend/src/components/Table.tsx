import type { ReactNode } from "react";
import { Table as Frame, Td, Th, Tr } from "@uju/board-ui";

/** 머리글을 글로 받는 표입니다. 화면보다 넓으면 가로로 스크롤합니다. */
export function Table({ headers, children }: { headers: string[]; children: ReactNode }) {
  return (
    <Frame>
      <thead>
        <tr>
          {headers.map((header, index) => (
            <Th key={index}>{header}</Th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </Frame>
  );
}

export const Row = Tr;

/** 표의 셀입니다. `wrap` 이면 긴 글을 여러 줄로 적습니다. */
export function Cell({ children, wrap = false }: { children: ReactNode; wrap?: boolean }) {
  return (
    <Td className={wrap ? "min-w-48 whitespace-pre-wrap [overflow-wrap:anywhere]" : "whitespace-nowrap"}>{children}</Td>
  );
}
