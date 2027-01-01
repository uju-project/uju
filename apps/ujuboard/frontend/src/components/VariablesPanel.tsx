import { useMessages } from "@uju/board-ui/i18n";
import { useVariables } from "@/hooks/queries";
import { useListKeyboard } from "@/hooks/useListKeyboard";
import { APP } from "@/lib/messages";
import { cn } from "@uju/board-ui/cn";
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
    itemHeight: 24,
    onSelect: (index) => selectVariable(variables[index].name),
  });

  return (
    <section className="flex h-full min-h-0 flex-col" aria-label={t.variableList}>
      <div className="ide-panel-header gap-2 px-3">
        <div className="panel-title">{t.variables}</div>
      </div>
      <div {...listProps} className="min-h-0 flex-1 overflow-y-auto p-1 outline-none">
        {variables.map((variable) => (
          <button
            key={variable.name}
            ref={variable.name === selected ? selectedRef : undefined}
            type="button"
            tabIndex={-1}
            className={cn(
              "flex h-6 w-full items-center gap-2 rounded-sm border-l-2 border-transparent px-2 text-left focus-inset",
              "hover:bg-accent",
              variable.name === selected && "border-l-foreground/80 bg-accent text-foreground",
            )}
            onClick={() => {
              selectVariable(variable.name);
              focusList();
            }}
            title={variable.name}
          >
            <VariableKindIcon variable={variable} />
            <span className="min-w-0 flex-1 truncate text-[12px]">{variable.name}</span>
          </button>
        ))}
        {variables.length === 0 && <div className="p-4 text-[13px] text-muted-foreground">{t.noResults}</div>}
      </div>
    </section>
  );
}
