import { Filter, Loader2, RotateCcw, Save, Table2, UnfoldHorizontal, Upload, X } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import type { TablePage } from "@/api/types";
import { IconButton } from "@/components/ui/icon-button";
import { useDiscardTable, useRevertTable } from "@/hooks/queries";
import { TABLE } from "./messages";
import { useApplyRefusal, useApplyToOriginal } from "./useApplyToOriginal";

/** 표 탭의 머리입니다. 표의 이름과 원본 파일, 고친 표를 저장하고 되돌리는 버튼이 있습니다. */
export function TableToolbar({
  table,
  saving,
  onSave,
  filtersShown,
  onToggleFilters,
  onFit,
}: {
  table: TablePage;
  saving: boolean;
  onSave: () => void;
  filtersShown: boolean;
  onToggleFilters: () => void;
  onFit: () => void;
}) {
  const t = useMessages(TABLE);
  const discard = useDiscardTable();
  const revert = useRevertTable();
  const { apply, isPending: applying } = useApplyToOriginal();
  const refusal = useApplyRefusal(table);
  const { name, source, unsaved, edited } = table;
  return (
    <div className="ide-panel-header gap-2 px-3">
      <Table2 className="size-4 shrink-0 text-muted-foreground" />
      <span className="shrink-0 font-mono font-semibold">
        {name} {unsaved && <span aria-label={t.unsaved}>●</span>}
      </span>
      <span className="min-w-0 truncate text-meta text-muted-foreground" title={source ?? undefined}>
        {source}
      </span>
      <div className="ml-auto flex shrink-0 items-center gap-0.5">
        <IconButton label={t.saveHint} text={t.save} disabled={!unsaved || saving} onClick={onSave}>
          {saving ? <Loader2 className="animate-spin" /> : <Save />}
        </IconButton>
        {unsaved && (
          <IconButton
            label={t.discardHint}
            text={t.discard}
            disabled={discard.isPending}
            onClick={() => window.confirm(t.confirmDiscard(name, table.unsaved_total)) && discard.mutate({ name })}
          >
            <X />
          </IconButton>
        )}
        {edited && (
          <>
            <IconButton
              label={refusal ?? t.applyHint}
              text={t.apply}
              disabled={refusal !== null || applying}
              onClick={() => apply(table)}
            >
              {applying ? <Loader2 className="animate-spin" /> : <Upload />}
            </IconButton>
            <IconButton
              label={t.revertHint}
              text={t.revert}
              disabled={revert.isPending}
              onClick={() => window.confirm(t.confirmRevert(name)) && revert.mutate({ name })}
            >
              <RotateCcw />
            </IconButton>
          </>
        )}
        <span className="mx-1 h-4 w-px bg-border" />
        <IconButton label={t.filters} pressed={filtersShown} onClick={onToggleFilters}>
          <Filter />
        </IconButton>
        <IconButton label={t.fitColumns} onClick={onFit}>
          <UnfoldHorizontal />
        </IconButton>
      </div>
    </div>
  );
}
