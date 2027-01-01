import { Braces, Hash, type LucideIcon, TableProperties } from "lucide-react";
import type { DataKind, Variable } from "@/api/types";
import { cx } from "@uju/board-ui";

const KINDS: Record<DataKind, { icon: LucideIcon; className: string }> = {
  scalar: { icon: Hash, className: "bg-emerald-500/12 text-emerald-700 dark:text-emerald-300" },
  array: { icon: Braces, className: "bg-sky-500/12 text-sky-700 dark:text-sky-300" },
  record: { icon: TableProperties, className: "bg-fuchsia-500/12 text-fuchsia-700 dark:text-fuchsia-300" },
};

/** 변수가 반환하는 값의 종류입니다. 시점마다 값이 있으면 `t` 를 붙입니다. 모르는 변수에는 아무것도 보이지 않습니다. */
export function VariableKindIcon({ variable }: { variable: Variable | undefined }) {
  if (!variable) return null;
  const { icon: Icon, className } = KINDS[variable.data_kind];
  const title = `${variable.time_dependent ? "t" : "static"} ${variable.data_kind}`;
  return (
    <span
      className={cx("relative inline-flex size-5 shrink-0 items-center justify-center rounded-sm", className)}
      title={title}
      aria-label={title}
    >
      <Icon className="size-3.5" strokeWidth={2} />
      {variable.time_dependent && (
        <span
          className={cx(
            "absolute -bottom-1 -right-1 flex h-3 min-w-3 items-center justify-center rounded-full bg-primary px-0.5",
            "text-[8px] leading-none text-on-primary",
          )}
        >
          t
        </span>
      )}
    </span>
  );
}
