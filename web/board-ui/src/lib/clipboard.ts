/**
 * 클립보드에 글이나 HTML 을 넣습니다. http 에서도 동작합니다.
 *
 * 브라우저의 클립보드 API(`navigator.clipboard`)는 https·localhost 처럼 안전한 주소에서만 열립니다. 내부망의 서버는
 * http 로 여는 일이 많으므로 `copy` 이벤트(`document.execCommand("copy")`)로 넣습니다. 이 방법은 주소와 상관없이 버튼을 누른
 * 직후에 동작합니다. 브라우저가 눌린 뒤 몇 초 안의 복사만 허락하므로 버튼의 클릭 처리 안에서 부릅니다.
 */
export function copyRich({ html, text }: { html?: string; text?: string }): boolean {
  const onCopy = (event: ClipboardEvent) => {
    if (!event.clipboardData) return;
    if (html !== undefined) event.clipboardData.setData("text/html", html);
    if (text !== undefined) event.clipboardData.setData("text/plain", text);
    event.preventDefault();
  };
  // 선택이 없으면 복사 명령이 이벤트를 내지 않는 브라우저가 있어 보이지 않는 글 상자를 잠시 고릅니다.
  const active = document.activeElement as HTMLElement | null;
  const holder = document.createElement("textarea");
  holder.value = " ";
  holder.setAttribute("readonly", "");
  holder.style.cssText = "position:fixed;top:0;left:-9999px;opacity:0;";
  document.body.appendChild(holder);
  holder.select();
  document.addEventListener("copy", onCopy);
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  } finally {
    document.removeEventListener("copy", onCopy);
    holder.remove();
    active?.focus?.({ preventScroll: true });
  }
  return copied;
}

/** 글을 클립보드에 넣고 성공했는지 돌려줍니다. */
export function copyText(text: string): boolean {
  return copyRich({ text });
}
