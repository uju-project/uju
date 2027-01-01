import type { Status } from "@/api/types";
import { cn } from "@uju/board-ui/cn";

const LEVELS: Record<Status["level"], string> = {
  success: "border-success/40 bg-success/10 text-success",
  warning: "border-warning/40 bg-warning/10 text-warning",
  error: "border-destructive/40 bg-destructive/10 text-destructive",
  info: "border-primary/40 bg-primary/10 text-primary",
};

/** 알림 하나를 상태의 색으로 보이는 상자입니다. */
export function StatusBox({ status }: { status: Status }) {
  return (
    <div className={cn("rounded-md border p-2.5", LEVELS[status.level])}>
      <div className="font-semibold">{status.title}</div>
      {status.detail && (
        <pre className="mt-1 whitespace-pre-wrap font-mono text-meta opacity-80">{status.detail}</pre>
      )}
    </div>
  );
}
