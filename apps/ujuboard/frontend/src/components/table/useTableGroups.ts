import { useMemo } from "react";
import { useMessages } from "@uju/board-ui/i18n";
import type { TableEntry, VariableTable } from "@/api/types";
import { useTables, useVariableTables } from "@/hooks/queries";
import { useVariable } from "@/store/useBoardStore";
import { TABLE } from "./messages";

/** 표 목록에서 함께 접고 펴는 표들입니다. */
export interface TableGroup {
  /** 접은 그룹을 기억하는 이름입니다. */
  id: string;
  kind: "edited" | "variable" | "folder";
  title: string;
  hint: string;
  items: TableItem[];
}

export interface TableItem {
  /** 목록에서 하나뿐인 이름입니다. 같은 표가 두 그룹에 들어 있으면 서로 다릅니다. */
  id: string;
  entry: TableEntry;
  /** 지금 변수가 이 표를 읽는 방법입니다. 변수의 표 그룹에만 있습니다. */
  usage?: VariableTable;
}

/**
 * 고친 표, 지금 변수가 읽는 표, 실행 탭의 표 폴더마다의 표입니다. 이름에 `query` 가 든 표만 남깁니다.
 *
 * 고친 표가 없으면 그 그룹을 뺍니다. 찾는 중에는 맞는 표가 없는 그룹을 모두 뺍니다.
 */
export function useTableGroups(query: string): TableGroup[] {
  const t = useMessages(TABLE);
  const variable = useVariable();
  const { data: list } = useTables();
  const { data: used } = useVariableTables(variable);
  return useMemo(() => {
    if (!list) return [];
    const needle = query.trim().toLowerCase();
    const group = ({ kind, title, hint }: Omit<TableGroup, "id" | "items">, entries: Omit<TableItem, "id">[]) => {
      const id = kind === "folder" ? `folder:${hint}` : kind;
      const items = entries
        .filter(({ entry }) => entry.name.toLowerCase().includes(needle))
        .map((item) => ({ ...item, id: `${id}/${item.entry.name}` }));
      return { id, kind, title, hint, items };
    };
    const matching = (test: (entry: TableEntry) => boolean) => list.tables.filter(test).map((entry) => ({ entry }));

    const byName = new Map(list.tables.map((entry) => [entry.name, entry]));
    const ofVariable = (used ?? []).flatMap((usage) => {
      const entry = byName.get(usage.name);
      return entry ? [{ entry, usage }] : [];
    });
    const groups: TableGroup[] = [
      group(
        { kind: "edited", title: t.editedTables, hint: t.editedTablesHint(list.edits_folder) },
        matching(({ edited, unsaved }) => edited || unsaved),
      ),
      ...(variable
        ? [group({ kind: "variable", title: t.variableTables(variable), hint: t.variableTablesHint }, ofVariable)]
        : []),
      ...list.folders.map((folder) =>
        group(
          { kind: "folder", title: fileName(folder), hint: folder },
          matching(({ source }) => source !== null && parentFolder(source) === folder),
        ),
      ),
    ];
    return groups.filter(({ kind, items }) => items.length > 0 || (kind !== "edited" && !needle));
  }, [list, used, variable, query, t]);
}

// 경로는 서버의 것이라 윈도우 경로일 수 있습니다.
const parentFolder = (path: string) => path.replace(/[\\/][^\\/]*$/, "");
const fileName = (path: string) => path.split(/[\\/]/).at(-1) || path;
