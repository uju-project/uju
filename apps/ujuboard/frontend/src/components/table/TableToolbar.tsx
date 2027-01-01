import { Filter, Loader2, RotateCcw, Save, Table2, UnfoldHorizontal, Upload, X } from "lucide-react";
import { Button, IconButton, useMessages } from "@uju/board-ui";
import type { TablePage } from "@/api/types";
import { confirm } from "@/components/ui/confirm";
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
  const askDiscard = async () => {
    const question = { title: t.discard, text: t.confirmDiscard(name, table.unsaved_total), danger: true };
    if (await confirm(question)) discard.mutate({ name });
  };
  const askRevert = async () => {
    if (await confirm({ title: t.revert, text: t.confirmRevert(name), danger: true })) revert.mutate({ name });
  };
  return (
    <div className="flex h-9 shrink-0 items-center gap-2 pl-4 pr-2">
      <Table2 className="size-4 shrink-0 text-ink-muted" />
      <span className="shrink-0 font-semibold">
        {name} {unsaved && <span aria-label={t.unsaved}>●</span>}
      </span>
      <span className="min-w-0 truncate text-xs text-ink-muted" title={source ?? undefined}>
        {source}
      </span>
      <div className="ml-auto flex shrink-0 items-center gap-0.5">
        <Button
          variant="ghost"
          icon={saving ? <Loader2 className="animate-spin" /> : <Save />}
          title={t.saveHint}
          disabled={!unsaved || saving}
          onClick={onSave}
        >
          {t.save}
        </Button>
        {unsaved && (
          <Button variant="ghost" icon={<X />} title={t.discardHint} disabled={discard.isPending} onClick={askDiscard}>
            {t.discard}
          </Button>
        )}
        {edited && (
          <>
            <Button
              variant="ghost"
              icon={applying ? <Loader2 className="animate-spin" /> : <Upload />}
              title={refusal ?? t.applyHint}
              disabled={refusal !== null || applying}
              onClick={() => apply(table)}
            >
              {t.apply}
            </Button>
            <Button
              variant="ghost"
              icon={<RotateCcw />}
              title={t.revertHint}
              disabled={revert.isPending}
              onClick={askRevert}
            >
              {t.revert}
            </Button>
          </>
        )}
        <span className="mx-1.5 h-4 w-px bg-hairline" aria-hidden />
        <IconButton label={t.filters} aria-pressed={filtersShown} onClick={onToggleFilters}>
          <Filter />
        </IconButton>
        <IconButton label={t.fitColumns} onClick={onFit}>
          <UnfoldHorizontal />
        </IconButton>
      </div>
    </div>
  );
}
