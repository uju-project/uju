import { type ReactNode, useState } from "react";
import { readJson, writeJson } from "@uju/board-ui/storage";
import { ChevronRight, ChevronsDownUp, Folder, FolderOpen, RefreshCw, Search } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { IconButton } from "@/components/ui/icon-button";
import { useTables } from "@/hooks/queries";
import { useListKeyboard } from "@/hooks/useListKeyboard";
import { useBoardStore } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";
import { EditedTablesBox } from "./EditedTablesBox";
import { TABLE } from "./messages";
import { TableListItem } from "./TableListItem";
import { type TableGroup, type TableItem, useTableGroups } from "./useTableGroups";

/** 접은 그룹을 브라우저에 기억합니다. 그룹의 이름마다 접었는지입니다. */
const COLLAPSED_KEY = "ujuboard.tableGroups";

/** 사이드바의 표 목록입니다. 표를 누르면 가운데 표 탭에 엽니다. */
export function TableListPanel() {
  const t = useMessages(TABLE);
  const openSide = useLayoutStore((state) => state.openSide);
  const { data: list, error, isFetching, refetch } = useTables();
  const [query, setQuery] = useState("");
  const [showEdits, setShowEdits] = useState(false);
  const groups = useTableGroups(query);
  const { isCollapsed, toggle, collapseAll } = useCollapsedGroups(groups);

  // 접은 그룹의 표는 키보드로도 고르지 않습니다.
  const items = groups.flatMap((group) => (isCollapsed(group) ? [] : group.items));
  const { current, open } = useSelectedItem(items);
  const { listProps, selectedRef, focusList } = useListKeyboard({
    count: items.length,
    current: current ? items.indexOf(current) : -1,
    itemHeight: 22,
    onSelect: (index) => open(items[index]),
  });

  return (
    <section className="flex h-full min-h-0 flex-col" aria-label={t.tableList}>
      <div className="ide-panel-header gap-1 px-3">
        <div className="panel-title">{t.tables}</div>
        <div className="ml-auto flex items-center gap-0.5">
          <IconButton label={t.editsFolderHint} pressed={showEdits} onClick={() => setShowEdits(!showEdits)}>
            <FolderOpen />
          </IconButton>
          <IconButton label={t.reload} onClick={() => refetch()}>
            <RefreshCw className={cn(isFetching && "animate-spin")} />
          </IconButton>
          <IconButton label={t.collapseAll} onClick={collapseAll}>
            <ChevronsDownUp />
          </IconButton>
        </div>
      </div>
      <div className="relative mx-2 mb-1.5">
        <Search className="pointer-events-none absolute left-1.5 top-[5px] size-3.5 text-muted-foreground" />
        <input
          value={query}
          placeholder={t.findTable}
          aria-label={t.findTable}
          className={cn(
            "h-6 w-full rounded-sm border border-input bg-background pl-6 pr-1.5 text-xs outline-none",
            "placeholder:text-muted-foreground focus:border-ring",
          )}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape") setQuery("");
            if (event.key !== "ArrowDown") return;
            event.preventDefault();
            focusList();
          }}
        />
      </div>
      {showEdits && list && <EditedTablesBox list={list} onClose={() => setShowEdits(false)} />}
      <div {...listProps} className="min-h-0 flex-1 overflow-y-auto pb-2 outline-none">
        {error && <Hint>{t.listFailed(error.message)}</Hint>}
        {list?.folders.length === 0 && (
          <Hint>
            {t.noFolders}{" "}
            <button type="button" className="text-primary hover:underline" onClick={() => openSide("run")}>
              {t.openRunTab}
            </button>
          </Hint>
        )}
        {groups.length === 0 && query.trim() && <Hint>{t.noMatch}</Hint>}
        {groups.map((group) => (
          <div key={group.id} role="group" aria-label={group.title}>
            <GroupHeader group={group} collapsed={isCollapsed(group)} onToggle={() => toggle(group)} />
            {!isCollapsed(group) && group.items.length === 0 && (
              <div className="py-0.5 pl-7 text-meta text-muted-foreground">
                {group.kind === "variable" ? t.noVariableTables : t.noTables}
              </div>
            )}
            {!isCollapsed(group) &&
              group.items.map((item) => (
                <TableListItem
                  key={item.id}
                  item={item}
                  selected={item === current}
                  buttonRef={item === current ? selectedRef : undefined}
                  onOpen={() => {
                    open(item);
                    focusList();
                  }}
                />
              ))}
          </div>
        ))}
      </div>
    </section>
  );
}

function useCollapsedGroups(groups: TableGroup[]) {
  const [collapsed, setCollapsed] = useState(() => readJson<Record<string, boolean>>(COLLAPSED_KEY, {}));
  const change = (next: Record<string, boolean>) => {
    setCollapsed(next);
    writeJson(COLLAPSED_KEY, next);
  };
  return {
    isCollapsed: ({ id }: TableGroup) => collapsed[id] ?? false,
    toggle: ({ id }: TableGroup) => change({ ...collapsed, [id]: !collapsed[id] }),
    collapseAll: () => change({ ...collapsed, ...Object.fromEntries(groups.map(({ id }) => [id, true])) }),
  };
}

/** 표 탭에 연 표의 항목과, 항목의 표를 여는 함수입니다. 같은 표가 여러 그룹에 있으면 누른 그룹의 항목입니다. */
function useSelectedItem(items: TableItem[]) {
  const table = useBoardStore((state) => state.table);
  const openTable = useLayoutStore((state) => state.openTable);
  const [clicked, setClicked] = useState<string | null>(null);
  const opened = items.filter(({ entry }) => entry.name === table);
  return {
    current: opened.find(({ id }) => id === clicked) ?? opened[0],
    open: ({ id, entry }: TableItem) => {
      setClicked(id);
      openTable(entry.name);
    },
  };
}

function GroupHeader({
  group: { kind, title, hint, items },
  collapsed,
  onToggle,
}: {
  group: TableGroup;
  collapsed: boolean;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      tabIndex={-1}
      aria-expanded={!collapsed}
      title={hint}
      className="flex h-[22px] w-full items-center gap-1 pl-1 pr-2 text-left hover:bg-accent/60"
      onClick={onToggle}
    >
      <ChevronRight
        className={cn("size-3.5 shrink-0 text-muted-foreground transition-transform", !collapsed && "rotate-90")}
      />
      {kind === "folder" && <Folder className="size-3.5 shrink-0 text-muted-foreground" />}
      <span className={cn("min-w-0 truncate", kind === "folder" ? "text-xs text-foreground/90" : "panel-title")}>
        {title}
      </span>
      <span className="ml-auto shrink-0 text-meta text-muted-foreground">{items.length}</span>
    </button>
  );
}

function Hint({ children }: { children: ReactNode }) {
  return <div className="p-3 text-xs text-muted-foreground">{children}</div>;
}
