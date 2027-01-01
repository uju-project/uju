import { useDeferredValue, useMemo, useState } from "react";
import { Search } from "lucide-react";
import { cx, INPUT, MENU, useMessages } from "@uju/board-ui";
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
      <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-ink-muted" aria-hidden />
      <input
        id={SEARCH_INPUT_ID}
        value={query}
        placeholder={t.searchHint}
        aria-label={t.searchVariables}
        className={cx(INPUT, "w-full pl-8.5")}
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
          className={cx(MENU, "absolute inset-x-0 top-full mt-1.5 max-h-[min(42rem,calc(100vh-4rem))] overflow-y-auto")}
          // 목록을 눌러도 검색창이 포커스를 잃지 않게 합니다. 포커스를 잃으면 고르기 전에 목록이 닫힙니다.
          onMouseDown={(event) => event.preventDefault()}
        >
          {hits.length === 0 && <div className="px-2.5 py-1.5 text-ink-muted">{t.noResults}</div>}
          {hits.map(({ item, name, description }, index) => (
            <div
              key={item.name}
              ref={index === active ? activeRef : undefined}
              role="option"
              aria-selected={index === active}
              className={cx(
                "flex cursor-pointer items-start gap-2 rounded-md px-2 py-1.5",
                index === active && "bg-tray",
              )}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(item.name)}
            >
              <VariableKindIcon variable={item} />
              <div className="min-w-0 flex-1">
                <div className="truncate">
                  <Highlighted text={item.name} positions={name} />
                </div>
                {item.description && (
                  <div className="truncate text-xs text-ink-muted">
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
