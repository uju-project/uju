import type { ReactNode } from "react";
import { AlertTriangle, Info, Loader2 } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { TablePage } from "@/api/types";
import type { useLastTableChange } from "@/hooks/queries";
import { formatCount } from "@/lib/format";
import { useBoardStore } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";
import { TABLE } from "./messages";

/** 표 위의 알림입니다. 표의 크기와 고친 값의 수, 실패한 요청, 사용자가 할 일을 적습니다. */
export function TableNotice({
  table,
  shown,
  error,
  change,
}: {
  table: TablePage;
  /** 필터에 맞는 행 수입니다. 필터를 쓰지 않으면 null 입니다. */
  shown: number | null;
  /** 행을 읽지 못한 이유입니다. */
  error: Error | null;
  /** 이 표에 마지막으로 보낸 요청입니다. */
  change: ReturnType<typeof useLastTableChange>;
}) {
  const t = useMessages(TABLE);
  const tablesChanged = useBoardStore((state) => state.tablesChanged);
  const openSide = useLayoutStore((state) => state.openSide);
  const { edited, unsaved, stale, source, edited_total: editedTotal } = table;
  const all = formatCount(table.total_all);
  const facts = [
    shown === null ? t.rows(all) : t.shownRows(formatCount(shown), all),
    t.valueColumns(table.columns.length),
    edited && (editedTotal === null ? t.editedTable : t.editedCells(formatCount(editedTotal))),
    unsaved && t.unsavedCells(formatCount(table.unsaved_total)),
  ];
  const failure = change?.error ?? error;
  const applied = change?.data && "backup" in change.data ? change.data : null;
  return (
    <div className="flex shrink-0 flex-col gap-0.5 border-b border-border px-3 py-1 text-meta">
      <div className="flex items-center gap-2 text-muted-foreground">
        <span className="shrink-0">{facts.filter(Boolean).join(" · ")}</span>
        {change?.status === "pending" && <Loader2 className="size-3 shrink-0 animate-spin" />}
        <span className="ml-auto min-w-0 truncate">{t.editHelp}</span>
      </div>
      {failure && <Line level="error">{failure.message}</Line>}
      {applied && <Line level="info">{t.applied(applied.backup)}</Line>}
      {stale && <Line level="warning">{source ? t.originalChangedNotice : t.originalMissingNotice}</Line>}
      {table.apply_blocked && <Line level="info">{t.cannotApply(table.apply_blocked)}</Line>}
      {unsaved && <Line level="info">{t.unsavedNotice}</Line>}
      {edited && !unsaved && tablesChanged && (
        <Line level="info">
          {t.savedNotice}{" "}
          <button type="button" className="underline hover:no-underline" onClick={() => openSide("run")}>
            {t.openRunTab}
          </button>
        </Line>
      )}
    </div>
  );
}

const LEVELS = { error: "text-destructive", warning: "text-warning", info: "text-primary" };

function Line({ level, children }: { level: keyof typeof LEVELS; children: ReactNode }) {
  const Icon = level === "info" ? Info : AlertTriangle;
  return (
    <div role={level === "error" ? "alert" : undefined} className={cn("flex items-center gap-1", LEVELS[level])}>
      <Icon className="size-3 shrink-0" />
      <span>{children}</span>
    </div>
  );
}
