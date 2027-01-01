import type { ReactNode } from "react";
import { cx, useMessages } from "@uju/board-ui";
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
      className="grid h-full grid-cols-2 bg-surface max-md:grid-cols-1 max-md:grid-rows-2"
    >
      <Column title={t.uses} names={data?.uses} dot="bg-uses" />
      <Column title={t.usedBy} names={data?.used_by} dot="bg-usedby">
        <HistoryButtons />
        <PanelActions panel="bottom" />
      </Column>
    </section>
  );
}

/** 한 방향의 변수 목록입니다. 제목 앞의 점(`dot`)은 그래프에서 그 방향의 선을 칠하는 색입니다. `children` 은 머리의 오른쪽에 두는 버튼입니다. */
function Column({
  title,
  names,
  dot,
  children,
}: {
  title: string;
  names: Neighbors | undefined;
  dot: string;
  children?: ReactNode;
}) {
  const t = useMessages(APP);
  const selected = useVariable() !== null;
  const count = names && names.strong.length + names.weak.length;
  return (
    <div className="flex min-h-0 min-w-0 flex-col max-md:[&+&]:border-t md:[&+&]:border-l">
      <div className="panel-header gap-2 pl-4 pr-2">
        <span className={cx("size-2 shrink-0 rounded-full", dot)} aria-hidden />
        <span className="panel-title">{title}</span>
        <span className="text-xs tabular-nums text-ink-muted">{count}</span>
        <div className="ml-auto flex">{children}</div>
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 pb-3">
        {!selected && <p className="py-1 text-ink-muted">{t.pickVariableForDependencies}</p>}
        {count === 0 && <p className="py-1 text-ink-muted">{t.none}</p>}
        <Chips label={t.strong} names={names?.strong} />
        <Chips label={t.weak} names={names?.weak} className="text-ink-muted" />
      </div>
    </div>
  );
}

function Chips({ label, names = [], className }: { label: string; names?: string[]; className?: string }) {
  const variables = useVariableMap();
  const selectVariable = useBoardStore((state) => state.selectVariable);
  if (names.length === 0) return null;
  return (
    <div>
      <div className="mb-1.5 text-xs text-ink-muted">
        {label} <span className="tabular-nums">{names.length}</span>
      </div>
      <div className="flex flex-wrap gap-1.5">
        {names.map((name) => (
          <button
            key={name}
            type="button"
            title={name}
            className={cx(
              "inline-flex h-7 max-w-full items-center gap-1.5 rounded-md bg-pressed pl-1 pr-2.5 transition-colors",
              "hover:bg-hover",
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
