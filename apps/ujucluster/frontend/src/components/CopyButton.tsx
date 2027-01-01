import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { copyText, useMessages } from "@uju/board-ui";
import { COMMON } from "@/lib/messages";

/** 글자를 클립보드에 복사하는 버튼입니다. 브라우저가 UNC 경로의 링크를 열지 못하므로 폴더 경로 옆에 둡니다. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const t = useMessages(COMMON);
  const [copied, setCopied] = useState(false);
  const copy = () => {
    if (!copyText(text)) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };
  return (
    <button
      type="button"
      onClick={copy}
      aria-label={t.copy(label)}
      title={copied ? t.copied : t.copy(label)}
      className="shrink-0 rounded p-[3px] text-ink-muted hover:bg-tray hover:text-ink"
    >
      {copied ? <Check className="size-3.5 text-success" /> : <Copy className="size-3.5" />}
    </button>
  );
}
