import type { ReactNode } from "react";
import clsx from "clsx";

const TONE = {
  neutral: "bg-tray text-ink-secondary",
  primary: "bg-primary/10 text-primary",
  info: "bg-info/10 text-info",
  success: "bg-success/10 text-success",
  warning: "bg-warning/10 text-warning",
  danger: "bg-danger/10 text-danger",
} as const;

export type BadgeTone = keyof typeof TONE;

/** 상태를 적는 작은 이름표입니다. 뜻은 옅은 바탕색과 글자색으로 알리고 테두리는 없습니다. */
export function Badge({
  tone = "neutral",
  title,
  className,
  children,
}: {
  tone?: BadgeTone;
  title?: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <span
      title={title}
      className={clsx(
        "inline-flex h-5 items-center whitespace-nowrap rounded-full px-2 text-xs font-medium tabular-nums",
        TONE[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}
