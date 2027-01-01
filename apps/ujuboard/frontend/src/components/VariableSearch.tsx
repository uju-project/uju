import { useDeferredValue, useMemo, useState } from "react";
import { Search } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { useVariableMap, useVariables } from "@/hooks/queries";
import { SEARCH_INPUT_ID } from "@/hooks/useShortcuts";
import { APP } from "@/lib/messages";
import { searchItems } from "@/lib/search";
import { useBoardStore } from "@/store/useBoardStore";
import { Highlighted, useOptions } from "./ui/options";
import { VariableKindIcon } from "./VariableKindIcon";

const MAX_RESULTS = 120;

/** 상단의 변수 검색입니다. 이름과 설명에서 찾습니다. 검색어가 없으면 최근에 고른 변수를 보입니다. */
export function VariableSearch() {
  const t = useMessages(APP);
  const selectVariable = useBoardStore((state) => state.selectVariable);
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const hits = useHits(useDeferredValue(query));

  const choose = (name: string) => {
    selectVariable(name);
    setQuery("");
    setOpen(false);
  };
  const { active, activeRef, setActive, onKeyDown } = useOptions({
    count: hits.length,
    onChoose: (index) => choose(hits[index].item.name),
    onClose: () => setOpen(false),
  });
  const show = () => {
    setOpen(true);
    setActive(0);
  };

  return (
    <div className="relative min-w-0 flex-1">
      <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
      <input
        id={SEARCH_INPUT_ID}
        value={query}
        placeholder={t.searchHint}
        aria-label={t.searchVariables}
        className={cn(
          "h-8 w-full rounded-lg border border-input bg-card pl-8 pr-2 text-ui outline-none",
          "placeholder:text-muted-foreground focus-visible:border-ring",
        )}
        onChange={(event) => {
          setQuery(event.target.value);
          show();
        }}
        onFocus={show}
        // 고른 뒤에도 포커스가 검색창에 있어 `onFocus` 가 다시 나지 않습니다. 그때는 눌러서 엽니다.
        onClick={show}
        onBlur={() => setOpen(false)}
        onKeyDown={(event) => {
          setOpen(true);
          onKeyDown(event);
        }}
      />
      {open && (query.trim() || hits.length > 0) && (
        <div
          role="listbox"
          aria-label={t.results}
          className={cn(
            "absolute inset-x-0 top-full z-30 mt-1 max-h-[min(42rem,calc(100vh-3rem))] divide-y divide-border/50",
            "overflow-y-auto rounded-lg bg-popover shadow-float",
          )}
          // 목록을 눌러도 검색창이 포커스를 잃지 않게 합니다. 포커스를 잃으면 고르기 전에 목록이 닫힙니다.
          onMouseDown={(event) => event.preventDefault()}
        >
          {hits.length === 0 && <div className="px-3 py-2 text-muted-foreground">{t.noResults}</div>}
          {hits.map(({ item, name, description }, index) => (
            <div
              key={item.name}
              ref={index === active ? activeRef : undefined}
              role="option"
              aria-selected={index === active}
              className={cn("flex cursor-pointer items-start gap-2 px-2.5 py-1", index === active && "bg-accent")}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(item.name)}
            >
              <VariableKindIcon variable={item} />
              <div className="min-w-0 flex-1">
                <div className="truncate text-[12px]">
                  <Highlighted text={item.name} positions={name} />
                </div>
                {item.description && (
                  <div className="truncate text-meta text-muted-foreground">
                    <Highlighted text={item.description} positions={description} />
                  </div>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

/** 검색 결과입니다. 검색어가 없으면 최근에 고른 변수를 나중 것부터 한 번씩 보입니다. */
function useHits(query: string) {
  const { data: variables } = useVariables();
  const byName = useVariableMap();
  const history = useBoardStore((state) => state.history.entries);
  return useMemo(() => {
    const recent = () => [...new Set([...history].reverse())].flatMap((name) => byName.get(name) ?? []);
    return searchItems(query.trim() ? (variables ?? []) : recent(), query, MAX_RESULTS);
  }, [query, variables, byName, history]);
}
