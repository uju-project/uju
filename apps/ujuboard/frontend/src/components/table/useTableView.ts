import { useMemo, useState } from "react";
import { readJson, writeJson } from "@uju/board-ui/storage";
import { useTableRows } from "@/hooks/queries";
import { useDebounced } from "@/hooks/useDebounced";
import { cellText, type Column } from "./cells";

/** 필터를 펼쳤는지를 브라우저에 기억합니다. 모든 표에 같습니다. */
const FILTERS_SHOWN_KEY = "ujuboard.tableFilters";

/** 필터를 입력하는 동안 기다렸다가 서버에 요청하는 시간(ms)입니다. */
const TYPING_MS = 300;

/** 표에서 볼 행입니다. 필터와 정렬, 화면에 보이는 줄의 범위로 행을 읽습니다. */
export function useTableView(table: string) {
  const [filtersShown, setFiltersShown] = useState(() => readJson(FILTERS_SHOWN_KEY, false));
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sort, setSort] = useState<string | null>(null);
  const [shown, setShown] = useState<[number, number]>([0, 0]);
  const typed = useDebounced(filters, TYPING_MS);
  // 접은 필터는 쓰지 않습니다. 보이지 않는 조건으로 행이 빠지지 않습니다.
  const query = useMemo(() => ({ filters: filtersShown ? typed : {}, sort }), [filtersShown, typed, sort]);
  const { rows, ...received } = useTableRows(table, query, shown);
  return {
    query,
    rows,
    ...received,
    /** 받은 행에서 열 하나의 글자들입니다. */
    textsOf: (column: Column) => [...rows.values()].map((row) => cellText(row, column)),
    /** 화면에 보이는 첫 줄과 마지막 줄을 정합니다. */
    show: setShown,
    filtered: Object.values(query.filters).some((condition) => condition.trim() !== ""),
    filters,
    setFilter: ({ id }: Column, condition: string) => setFilters((old) => ({ ...old, [id]: condition })),
    filtersShown,
    toggleFilters: () => {
      setFiltersShown(!filtersShown);
      writeJson(FILTERS_SHOWN_KEY, !filtersShown);
    },
    sortOf: ({ id }: Column) => (sort === id ? "ascending" : sort === `-${id}` ? "descending" : null),
    /** 누를 때마다 오름차순, 내림차순, 원래 순서로 바꿉니다. */
    cycleSort: ({ id }: Column) => setSort(sort === id ? `-${id}` : sort === `-${id}` ? null : id),
  } as const;
}

export type TableView = ReturnType<typeof useTableView>;
