import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { COMMON } from "@/lib/messages";

/** 글자를 클립보드에 복사하는 버튼입니다. 브라우저가 UNC 경로의 링크를 열지 못하므로 폴더 경로 옆에 둡니다. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const t = useMessages(COMMON);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await writeClipboard(text);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  };
  return (
    <button
      type="button"
      onClick={copy}
      aria-label={t.copy(label)}
      title={copied ? t.copied : t.copy(label)}
      className="shrink-0 rounded p-[3px] text-muted-foreground hover:bg-accent hover:text-foreground"
    >
      {copied ? <Check className="h-3.5 w-3.5 text-success" /> : <Copy className="h-3.5 w-3.5" />}
    </button>
  );
}

async function writeClipboard(text: string) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // http 로 연 화면에는 clipboard 가 없습니다. 보이지 않는 입력칸에 넣어 복사합니다.
    const area = document.createElement("textarea");
    area.value = text;
    area.style.cssText = "position: fixed; opacity: 0";
    document.body.append(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
}
