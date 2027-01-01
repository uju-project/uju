import type { Ref } from "react";
import { AlertTriangle, RotateCcw, Table2 } from "lucide-react";
import { cx, useMessages } from "@uju/board-ui";
import { confirm } from "@/components/ui/confirm";
import { useRevertTable } from "@/hooks/queries";
import { TABLE } from "./messages";
import type { TableItem } from "./useTableGroups";

/** 표 목록의 표 하나입니다. 이름 옆에 표의 상태를 표시합니다. 고친 표에는 되돌리는 버튼이 있습니다. */
export function TableListItem({
  item: { entry, usage },
  selected,
  buttonRef,
  onOpen,
}: {
  item: TableItem;
  selected: boolean;
  buttonRef?: Ref<HTMLButtonElement>;
  onOpen: () => void;
}) {
  const t = useMessages(TABLE);
  const revert = useRevertTable();
  const { name, source, edited, unsaved, stale } = entry;
  const hint = [
    source ?? name,
    usage?.in_code && t.inCode,
    usage?.read && t.readInCompute,
    unsaved && t.hasUnsaved,
    edited && t.usedInCompute,
    stale && (source ? t.originalChanged : t.originalMissing),
  ];
  return (
    <div
      className={cx(
        "group flex h-7 items-center rounded-md pr-1 text-ink-secondary hover:bg-tray hover:text-ink",
        selected && "bg-tray font-medium text-ink",
      )}
    >
      <button
        ref={buttonRef}
        type="button"
        tabIndex={-1}
        title={hint.filter(Boolean).join("\n")}
        className="flex h-full min-w-0 flex-1 items-center gap-1.5 rounded-md pl-6 text-left focus-inset"
        onClick={onOpen}
      >
        <Table2 className="size-3.5 shrink-0 text-ink-muted" />
        <span className={cx("min-w-0 flex-1 truncate font-mono text-xs", edited && "text-warning")}>{name}</span>
        {usage?.read && !usage.in_code && <span className="text-xs text-ink-muted">{t.readMark}</span>}
        {stale && <AlertTriangle className="size-3 shrink-0 text-warning" aria-label={t.staleMark} />}
        {edited && !unsaved && <span className="text-xs font-semibold text-warning">{t.editedMark}</span>}
        {unsaved && (
          <span className="leading-none" aria-label={t.unsaved}>
            ●
          </span>
        )}
      </button>
      {edited && (
        <button
          type="button"
          tabIndex={-1}
          aria-label={t.revertTable(name)}
          title={t.revert}
          disabled={revert.isPending}
          className={cx(
            "hidden shrink-0 rounded-sm p-1 text-ink-muted hover:bg-tray hover:text-ink",
            "disabled:opacity-50 group-hover:flex",
          )}
          onClick={async () => {
            const question = { title: t.revert, text: t.confirmRevert(name), danger: true };
            if (await confirm(question)) revert.mutate({ name });
          }}
        >
          <RotateCcw className="size-3" />
        </button>
      )}
    </div>
  );
}
