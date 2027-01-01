import { Notice, type NoticeTone } from "@uju/board-ui";
import type { Status } from "@/api/types";

const TONES: Record<Status["level"], NoticeTone> = {
  success: "success",
  warning: "warning",
  error: "danger",
  info: "info",
};

/** 서버가 보낸 알림 하나입니다. 제목 아래에 자세한 내용을 고정폭 글자로 적습니다. */
export function StatusBox({ status }: { status: Status }) {
  return (
    <Notice tone={TONES[status.level]}>
      <div className="font-medium">{status.title}</div>
      {status.detail && <div className="mt-1 font-mono text-xs text-ink-secondary">{status.detail}</div>}
    </Notice>
  );
}
