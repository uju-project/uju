import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";

const TONES = {
  green: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300/75",
  blue: "bg-sky-500/10 text-sky-700 dark:text-sky-300/75",
  amber: "bg-amber-500/10 text-amber-700 dark:text-amber-300/75",
  violet: "bg-violet-500/10 text-violet-700 dark:text-violet-300/75",
};

const DTYPE_TONES: Record<string, keyof typeof TONES> = { float: "green", int: "blue", str: "amber", bool: "violet" };

export function Badge({ tone, children }: { tone: keyof typeof TONES; children: ReactNode }) {
  return (
    <span className={cn("shrink-0 rounded px-1.5 py-0.5 text-[11px] font-medium leading-tight", TONES[tone])}>
      {children}
    </span>
  );
}

/** 값의 타입과 배열의 모양입니다. `float`, `2400×12` 처럼 적습니다. */
export function TypeBadges({ dtype, shape }: { dtype: string | null; shape: number[] | null }) {
  return (
    <>
      {dtype && <Badge tone={DTYPE_TONES[dtype] ?? "green"}>{dtype}</Badge>}
      {shape && <Badge tone="blue">{shape.join("×")}</Badge>}
    </>
  );
}
