import { Columns3, Search } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { Popover } from "@/components/Menu";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/field";
import { Segmented } from "@/components/ui/segmented";
import { columnLabel, DEFAULT_COLUMNS, JOB_COLUMNS } from "./columns";
import { jobsView } from "./view";

const ko = {
  title: "작업",
  scope: "볼 작업의 범위",
  mine: "내 작업",
  everyone: "모든 사람",
  search: "작업 검색",
  searchHint: "이름·번호·폴더 검색",
  columns: "컬럼",
  columnsHint: "보일 컬럼 고르기",
  resetColumns: "기본값으로 되돌리기",
  columnsSaved: "고른 컬럼과 정렬은 이 브라우저에 저장됩니다.",
};
const en: typeof ko = {
  title: "Jobs",
  scope: "Whose jobs to show",
  mine: "My jobs",
  everyone: "Everyone",
  search: "Search jobs",
  searchHint: "Search name, number, folder",
  columns: "Columns",
  columnsHint: "Choose the columns to show",
  resetColumns: "Reset to defaults",
  columnsSaved: "The chosen columns and sort order are saved in this browser.",
};
const MESSAGES = { ko, en };

/** 작업 목록의 제목 줄입니다. 볼 작업의 범위와 컬럼을 고르고 작업을 검색합니다. */
export function JobsToolbar({ query, onQuery }: { query: string; onQuery: (query: string) => void }) {
  const t = useMessages(MESSAGES);
  const { scope } = jobsView.use();
  return (
    <div className="flex min-h-14 flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2 sm:px-6">
      <h1 className="text-xl font-semibold tracking-tight">{t.title}</h1>
      <Segmented
        label={t.scope}
        value={scope}
        options={[
          { value: "mine", label: t.mine },
          { value: "all", label: t.everyone },
        ]}
        onChange={(next) => jobsView.set({ scope: next })}
      />
      <div className="flex min-w-0 flex-1 basis-64 items-center justify-end gap-2">
        <div className="relative min-w-0 flex-1 sm:max-w-64">
          <Search className="pointer-events-none absolute inset-y-0 left-3 my-auto h-4 w-4 text-muted-foreground" />
          <Input
            type="search"
            aria-label={t.search}
            placeholder={t.searchHint}
            className="pl-9"
            value={query}
            onChange={(event) => onQuery(event.target.value)}
          />
        </div>
        <ColumnsMenu />
      </div>
    </div>
  );
}

function ColumnsMenu() {
  const t = useMessages(MESSAGES);
  const { columns } = jobsView.use();
  const toggle = (key: string, on: boolean) =>
    jobsView.set({ columns: on ? [...columns, key] : columns.filter((column) => column !== key) });
  return (
    <Popover
      className="w-56 px-3 py-2.5"
      trigger={(props) => (
        <Button variant="outline" title={t.columnsHint} {...props}>
          <Columns3 /> {t.columns}
        </Button>
      )}
    >
      {() => (
        <div className="flex flex-col gap-1.5">
          {JOB_COLUMNS.map((column) => (
            <Checkbox
              key={column.key}
              label={columnLabel(column)}
              checked={column.locked || columns.includes(column.key)}
              disabled={column.locked}
              onChange={(on) => toggle(column.key, on)}
            />
          ))}
          <button
            type="button"
            className="mt-1 border-t border-border pt-2 text-left text-meta text-muted-foreground hover:text-foreground"
            onClick={() => jobsView.set({ columns: DEFAULT_COLUMNS })}
          >
            {t.resetColumns}
          </button>
          <p className="text-meta text-muted-foreground">{t.columnsSaved}</p>
        </div>
      )}
    </Popover>
  );
}
