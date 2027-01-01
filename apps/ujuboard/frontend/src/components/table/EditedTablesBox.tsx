import type { ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, Check, Copy, FolderOpen, Loader2, Upload, X } from "lucide-react";
import { Button, IconButton, useMessages } from "@uju/board-ui";
import { api } from "@/api/client";
import type { TableEntry, TableList } from "@/api/types";
import { useLastTableChange } from "@/hooks/queries";
import { useCopy } from "@/hooks/useCopy";
import { TABLE } from "./messages";
import { useApplyRefusal, useApplyToOriginal } from "./useApplyToOriginal";

/**
 * 표 목록에서 펴는 「고친 표 폴더」입니다. 고친 표를 둔 폴더를 열고, 고친 표를 원본에 반영합니다.
 *
 * 폴더는 보드 서버가 브라우저와 같은 PC 에서 실행 중일 때만 열 수 있습니다. 다른 PC 면 경로를 복사합니다.
 */
export function EditedTablesBox({ list, onClose }: { list: TableList; onClose: () => void }) {
  const t = useMessages(TABLE);
  const openFolder = useMutation({ mutationFn: api.openTableFolder });
  const { copy, status: copied } = useCopy(() => list.edits_folder);
  const edited = list.tables.filter((table) => table.edited || table.unsaved);
  return (
    <section
      aria-label={t.editsFolder}
      className="mx-2 mb-2 max-h-[60%] shrink-0 divide-y overflow-y-auto rounded-lg bg-surface text-xs shadow-card"
    >
      <div className="flex h-9 items-center pl-3 pr-0.5">
        <span className="panel-title">{t.editsFolder}</span>
        <IconButton label={t.close} className="ml-auto" onClick={onClose}>
          <X />
        </IconButton>
      </div>
      <Part>
        <p className="select-all break-all font-mono">{list.edits_folder}</p>
        <div className="flex flex-wrap gap-2">
          {list.can_open_folder && (
            <Button icon={<FolderOpen />} disabled={openFolder.isPending} onClick={() => openFolder.mutate()}>
              {t.openFolder}
            </Button>
          )}
          <Button icon={copied === "success" ? <Check /> : <Copy />} onClick={copy}>
            {copied === "success" ? t.copied : copied === "error" ? t.copyFailed : t.copyPath}
          </Button>
        </div>
        {!list.can_open_folder && <p className="text-ink-muted">{t.folderOnServer}</p>}
        {openFolder.error && <Failure message={openFolder.error.message} />}
      </Part>
      {edited.map((entry) => (
        <EditedTable key={entry.name} entry={entry} />
      ))}
      {edited.length === 0 && <Part>{t.noEditedTables}</Part>}
      <Part>
        <span className="text-ink-muted" title={list.backups}>
          {t.backupsNote}
        </span>
      </Part>
    </section>
  );
}

function EditedTable({ entry }: { entry: TableEntry }) {
  const t = useMessages(TABLE);
  const { apply, isPending } = useApplyToOriginal();
  const refusal = useApplyRefusal(entry);
  const error = useLastTableChange(entry.name)?.error;
  return (
    <Part>
      <div className="flex items-center gap-1.5">
        <span className="min-w-0 flex-1 truncate font-mono text-xs text-warning">{entry.name}</span>
        {entry.stale && (
          <span className="flex shrink-0 items-center gap-0.5 text-warning">
            <AlertTriangle className="size-3" />
            {t.staleMark}
          </span>
        )}
        {entry.unsaved && <span className="shrink-0">● {t.unsaved}</span>}
      </div>
      <p className="break-all text-ink-muted">
        {t.original}: <span className="font-mono">{entry.source ?? t.none}</span>
      </p>
      <Button
        icon={isPending ? <Loader2 className="animate-spin" /> : <Upload />}
        title={t.applyHint}
        disabled={refusal !== null || isPending}
        onClick={() => apply(entry)}
      >
        {t.apply}
      </Button>
      {refusal && <p className="text-ink-muted">{refusal}</p>}
      {error && <Failure message={error.message} />}
    </Part>
  );
}

function Failure({ message }: { message: string }) {
  return (
    <p role="alert" className="text-danger">
      {message}
    </p>
  );
}

function Part({ children }: { children: ReactNode }) {
  return <div className="space-y-1.5 px-3 py-2.5 leading-4">{children}</div>;
}
