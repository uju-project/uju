import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";

const TONES = {
  neutral: "bg-foreground/[0.07] text-muted-foreground",
  active: "bg-primary/10 text-primary",
  success: "bg-success/10 text-success",
  warning: "bg-warning/15 text-warning",
  danger: "bg-destructive/10 text-destructive",
};

export type Tone = keyof typeof TONES;

export function Badge({ tone, title, children }: { tone: Tone; title?: string; children: ReactNode }) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center whitespace-nowrap rounded-md px-1.5 py-0.5 text-[12px] font-medium leading-4",
        TONES[tone],
      )}
    >
      {children}
    </span>
  );
}
