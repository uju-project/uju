import type { Cell } from "@/api/types";

/** 엑셀에 붙여넣을 수 있는 탭 구분 문서입니다. */
export function tsv(rows: Cell[][]): string {
  return rows.map((row) => row.map((cell) => cell ?? "").join("\t")).join("\n");
}

/** 글을 클립보드에 복사합니다. 브라우저는 https 나 localhost 가 아닌 주소에서 클립보드 API 를 막습니다. */
export async function copyText(text: string): Promise<void> {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  if (!copyWithTextarea(text)) throw new Error("The browser refused the copy command.");
}

/** 화면 밖의 입력칸에 글을 넣고 복사 명령을 실행합니다. 포커스는 원래 요소로 되돌립니다. */
function copyWithTextarea(text: string): boolean {
  const focused = document.activeElement;
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.className = "fixed -left-[9999px] top-0";
  document.body.append(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (focused instanceof HTMLElement) focused.focus({ preventScroll: true });
  return copied;
}
