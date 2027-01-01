import type { ReactNode } from "react";
import clsx from "clsx";
import { CircleAlert, CircleCheck, Info, TriangleAlert } from "lucide-react";

const TONE = {
  info: { box: "bg-info/10", icon: "text-info", Icon: Info },
  success: { box: "bg-success/10", icon: "text-success", Icon: CircleCheck },
  warning: { box: "bg-warning/10", icon: "text-warning", Icon: TriangleAlert },
  danger: { box: "bg-danger/10", icon: "text-danger", Icon: CircleAlert },
} as const;

export type NoticeTone = keyof typeof TONE;

/**
 * 화면 안에 두는 알림 한 덩어리입니다. 뜻은 앞의 아이콘과 옅은 바탕색으로 알리고 글자는 본문색입니다.
 * `actions` 는 오른쪽 끝에 두는 버튼입니다.
 */
export function Notice({
  tone = "info",
  actions,
  className,
  children,
}: {
  tone?: NoticeTone;
  actions?: ReactNode;
  className?: string;
  children: ReactNode;
}) {
  const { box, icon, Icon } = TONE[tone];
  return (
    <div
      role={tone === "danger" ? "alert" : undefined}
      className={clsx("flex items-start gap-2.5 rounded-lg px-3 py-2.5 text-sm text-ink", box, className)}
    >
      <Icon className={clsx("mt-px size-4 shrink-0", icon)} aria-hidden="true" />
      {/* 서버가 보낸 문장은 줄바꿈 그대로 적고, 긴 경로는 어디서든 접습니다. */}
      <div className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere]">{children}</div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  );
}
