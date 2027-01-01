import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Neighbors } from "@/api/types";
import { useDependencies, useVariableMap } from "@/hooks/queries";
import { APP } from "@/lib/messages";
import { useBoardStore, useVariable } from "@/store/useBoardStore";
import { HistoryButtons } from "./HistoryButtons";
import { PanelActions } from "./PanelActions";
import { VariableKindIcon } from "./VariableKindIcon";

/** 아래쪽 패널입니다. 왼쪽에는 고른 변수가 사용하는 변수를, 오른쪽에는 그 변수를 사용하는 변수를 보입니다. */
export function DependencyPanel() {
  const t = useMessages(APP);
  const { data } = useDependencies(useVariable());
  return (
    <section
      aria-label={t.dependencies}
      className="grid h-full grid-cols-2 bg-card max-md:grid-cols-1 max-md:grid-rows-2"
    >
      <Column title={t.uses} names={data?.uses} color="text-uses" />
      <Column title={t.usedBy} names={data?.used_by} color="text-usedby">
        <HistoryButtons />
        <PanelActions panel="bottom" />
      </Column>
    </section>
  );
}

/** 한 방향의 변수 목록입니다. `children` 은 머리의 오른쪽에 두는 버튼입니다. */
function Column({
  title,
  names,
  color,
  children,
}: {
  title: string;
  names: Neighbors | undefined;
  color: string;
  children?: ReactNode;
}) {
  const t = useMessages(APP);
  const selected = useVariable() !== null;
  const count = names && names.strong.length + names.weak.length;
  return (
    <div className="flex min-h-0 min-w-0 flex-col [&+&]:border-border/60 max-md:[&+&]:border-t md:[&+&]:border-l">
      <div className="ide-panel-header gap-2 pl-3 pr-1">
        <span className="panel-title">{title}</span>
        <span className="text-meta tabular-nums text-muted-foreground">{count}</span>
        <div className="ml-auto flex">{children}</div>
      </div>
      <div className="min-h-0 flex-1 space-y-2.5 overflow-y-auto px-2.5 py-2">
        {!selected && <p className="px-1 text-muted-foreground">{t.pickVariableForDependencies}</p>}
        {count === 0 && <p className="px-1 text-muted-foreground">{t.none}</p>}
        <Chips label={t.strong} names={names?.strong} className={color} />
        <Chips label={t.weak} names={names?.weak} className={cn(color, "opacity-65")} />
      </div>
    </div>
  );
}

function Chips({ label, names = [], className }: { label: string; names?: string[]; className: string }) {
  const variables = useVariableMap();
  const selectVariable = useBoardStore((state) => state.selectVariable);
  if (names.length === 0) return null;
  return (
    <div>
      <div className="mb-1.5 text-meta text-muted-foreground">
        {label} ({names.length})
      </div>
      <div className="flex flex-wrap gap-1.5">
        {names.map((name) => (
          <button
            key={name}
            type="button"
            title={name}
            className={cn(
              "inline-flex max-w-full items-center gap-1.5 rounded-sm border border-border bg-secondary py-0.5 pl-1.5",
              "pr-2 text-[12px] hover:bg-accent",
              className,
            )}
            onClick={() => selectVariable(name)}
          >
            <VariableKindIcon variable={variables.get(name)} />
            <span className="truncate">{name}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
