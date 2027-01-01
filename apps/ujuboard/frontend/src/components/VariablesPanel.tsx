import { cx, useMessages } from "@uju/board-ui";
import { useVariables } from "@/hooks/queries";
import { useListKeyboard } from "@/hooks/useListKeyboard";
import { APP } from "@/lib/messages";
import { useBoardStore, useVariable } from "@/store/useBoardStore";
import { VariableKindIcon } from "./VariableKindIcon";

/** 사이드바의 변수 목록입니다. */
export function VariablesPanel() {
  const t = useMessages(APP);
  const selected = useVariable();
  const selectVariable = useBoardStore((state) => state.selectVariable);
  const { data: variables = [] } = useVariables();

  const { listProps, selectedRef, focusList } = useListKeyboard({
    count: variables.length,
    current: variables.findIndex((variable) => variable.name === selected),
    itemHeight: 28,
    onSelect: (index) => selectVariable(variables[index].name),
  });

  return (
    <section className="flex h-full min-h-0 flex-col" aria-label={t.variableList}>
      <div className="panel-header gap-2 px-3">
        <div className="panel-title">{t.variables}</div>
        <span className="ml-auto text-xs tabular-nums text-ink-muted">{variables.length || ""}</span>
      </div>
      <div {...listProps} className="min-h-0 flex-1 overflow-y-auto px-2 pb-2 outline-none">
        {variables.map((variable) => (
          <button
            key={variable.name}
            ref={variable.name === selected ? selectedRef : undefined}
            type="button"
            tabIndex={-1}
            className={cx(
              "flex h-7 w-full items-center gap-2 rounded-md px-1.5 text-left text-ink-secondary focus-inset",
              "hover:bg-tray hover:text-ink",
              variable.name === selected && "bg-tray font-medium text-ink",
            )}
            onClick={() => {
              selectVariable(variable.name);
              focusList();
            }}
            title={variable.name}
          >
            <VariableKindIcon variable={variable} />
            <span className="min-w-0 flex-1 truncate">{variable.name}</span>
          </button>
        ))}
        {variables.length === 0 && <div className="px-1.5 py-3 text-ink-muted">{t.noResults}</div>}
      </div>
    </section>
  );
}
