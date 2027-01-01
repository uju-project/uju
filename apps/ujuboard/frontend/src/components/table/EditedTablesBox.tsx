import type { ReactNode } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, Check, Copy, FolderOpen, Loader2, Upload, X } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import type { TableEntry, TableList } from "@/api/types";
import { Button } from "@/components/ui/button";
import { IconButton } from "@/components/ui/icon-button";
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
      className={cn(
        "mx-2 mb-1.5 max-h-[60%] shrink-0 divide-y divide-border overflow-y-auto rounded-sm border border-border",
        "bg-background text-meta",
      )}
    >
      <div className="flex h-6 items-center pl-2">
        <span className="panel-title">{t.editsFolder}</span>
        <IconButton label={t.close} className="ml-auto" onClick={onClose}>
          <X />
        </IconButton>
      </div>
      <Part>
        <p className="select-all break-all font-mono">{list.edits_folder}</p>
        <div className="flex gap-1">
          {list.can_open_folder && (
            <Button variant="outline" size="xs" disabled={openFolder.isPending} onClick={() => openFolder.mutate()}>
              <FolderOpen className="size-3" />
              {t.openFolder}
            </Button>
          )}
          <Button variant="outline" size="xs" onClick={copy}>
            {copied === "success" ? <Check className="size-3" /> : <Copy className="size-3" />}
            {copied === "success" ? t.copied : copied === "error" ? t.copyFailed : t.copyPath}
          </Button>
        </div>
        {!list.can_open_folder && <p className="text-muted-foreground">{t.folderOnServer}</p>}
        {openFolder.error && <Failure message={openFolder.error.message} />}
      </Part>
      {edited.map((entry) => (
        <EditedTable key={entry.name} entry={entry} />
      ))}
      {edited.length === 0 && <Part>{t.noEditedTables}</Part>}
      <Part>
        <span className="text-muted-foreground" title={list.backups}>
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
      <p className="break-all text-muted-foreground">
        {t.original}: <span className="font-mono">{entry.source ?? t.none}</span>
      </p>
      <Button
        variant="outline"
        size="xs"
        title={t.applyHint}
        disabled={refusal !== null || isPending}
        onClick={() => apply(entry)}
      >
        {isPending ? <Loader2 className="size-3 animate-spin" /> : <Upload className="size-3" />}
        {t.apply}
      </Button>
      {refusal && <p className="text-muted-foreground">{refusal}</p>}
      {error && <Failure message={error.message} />}
    </Part>
  );
}

function Failure({ message }: { message: string }) {
  return (
    <p role="alert" className="text-destructive">
      {message}
    </p>
  );
}

function Part({ children }: { children: ReactNode }) {
  return <div className="space-y-1 px-2 py-1.5 leading-4">{children}</div>;
}
