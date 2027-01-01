import { Braces, Hash, type LucideIcon, TableProperties } from "lucide-react";
import type { DataKind, Variable } from "@/api/types";
import { cn } from "@uju/board-ui/cn";

const KINDS: Record<DataKind, { icon: LucideIcon; className: string }> = {
  scalar: { icon: Hash, className: "border-emerald-500/45 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300" },
  array: { icon: Braces, className: "border-sky-500/45 bg-sky-500/10 text-sky-700 dark:text-sky-300" },
  record: {
    icon: TableProperties,
    className: "border-fuchsia-500/45 bg-fuchsia-500/10 text-fuchsia-700 dark:text-fuchsia-300",
  },
};

/** 변수가 반환하는 값의 종류입니다. 시점마다 값이 있으면 `t` 를 붙입니다. 모르는 변수에는 아무것도 보이지 않습니다. */
export function VariableKindIcon({ variable }: { variable: Variable | undefined }) {
  if (!variable) return null;
  const { icon: Icon, className } = KINDS[variable.data_kind];
  const title = `${variable.time_dependent ? "t" : "static"} ${variable.data_kind}`;
  return (
    <span
      className={cn("relative inline-flex h-5 w-5 shrink-0 items-center justify-center rounded border", className)}
      title={title}
      aria-label={title}
    >
      <Icon className="h-3.5 w-3.5" strokeWidth={2} />
      {variable.time_dependent && (
        <span
          className={cn(
            "absolute -bottom-1 -right-1 flex h-3 min-w-3 items-center justify-center rounded-full border",
            "border-background bg-primary px-0.5 text-[8px] leading-none text-primary-foreground",
          )}
        >
          t
        </span>
      )}
    </span>
  );
}
