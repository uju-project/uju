import { cn } from "@uju/board-ui/cn";
import { pick, useMessages } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import type { AdminState, ClusterNode } from "@/api/types";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { useAction } from "@/hooks/queries";
import type { Selection } from "@/hooks/useSelection";
import { ADMIN_STATES } from "./adminStates";

const ko = {
  selectAll: "전체 선택",
  selected: (count: number) => `${count}대 선택`,
  selectHint: "카드를 눌러 고릅니다 (Ctrl·⌘ 하나씩, Shift 범위)",
  clear: "선택 해제",
  approve: (count: number) => `승인 ${count}대`,
  approving: (count: number) => `${count}대 승인`,
  changing: (count: number) => `${count}대 상태 변경`,
  someFailed: (total: number, failed: string[]) => `${total}대 중 ${failed.length}대: ${failed.join(", ")}`,
};
const en: typeof ko = {
  selectAll: "Select all",
  selected: (count) => `${count} selected`,
  selectHint: "Click a card to select (Ctrl·⌘ one by one, Shift for a range)",
  clear: "Clear selection",
  approve: (count) => `Approve ${count}`,
  approving: (count) => `Approve ${count}`,
  changing: (count) => `Change state of ${count}`,
  someFailed: (total, failed) => `${failed.length} of ${total}: ${failed.join(", ")}`,
};
const MESSAGES = { ko, en };

/** 고른 노드를 한꺼번에 바꾸는 버튼입니다. */
export function BulkBar({ nodes, selection }: { nodes: ClusterNode[]; selection: Selection<string> }) {
  const t = useMessages(MESSAGES);
  const states = useMessages(ADMIN_STATES);
  const selected = nodes.filter((node) => selection.picked.has(node.name));
  const pending = selected.filter((node) => !node.approved);
  const count = selected.length;
  const change = useAction(t.changing(count), (state: AdminState) =>
    forEachNode(selected, (name) => api.setNodeState(name, state)),
  );
  const approve = useAction(t.approving(pending.length), () => forEachNode(pending, api.approveNode));
  const busy = change.isPending || approve.isPending;
  const clearAfter = { onSuccess: selection.clear };
  return (
    <div
      className={cn(
        "sticky top-2 z-10 flex min-h-12 flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-border",
        "bg-card px-4 py-2 shadow-sm",
      )}
    >
      <Checkbox
        label={t.selectAll}
        checked={count === nodes.length}
        partial={count > 0 && count < nodes.length}
        onChange={(all) => selection.pick(all ? nodes.map((node) => node.name) : [])}
      />
      <span className="text-meta text-muted-foreground">{count > 0 ? t.selected(count) : t.selectHint}</span>
      {count > 0 && (
        <div className="flex flex-wrap gap-1">
          {pending.length > 0 && (
            <Button size="xs" onClick={() => approve.mutate(undefined, clearAfter)} disabled={busy}>
              {t.approve(pending.length)}
            </Button>
          )}
          {states.map(({ value, label }) => (
            <Button
              key={value}
              size="xs"
              variant="outline"
              onClick={() => change.mutate(value, clearAfter)}
              disabled={busy}
            >
              {label}
            </Button>
          ))}
          <Button size="xs" variant="ghost" onClick={selection.clear} disabled={busy}>
            {t.clear}
          </Button>
        </div>
      )}
    </div>
  );
}

/** 여러 노드에 같은 요청을 보냅니다. 일부가 실패해도 나머지에 보내고, 실패한 노드를 모아 오류 하나로 알립니다. */
async function forEachNode(nodes: ClusterNode[], request: (name: string) => Promise<unknown>) {
  const failed: string[] = [];
  await Promise.all(
    nodes.map(({ name }) => request(name).catch((error: Error) => failed.push(`${name}(${error.message})`))),
  );
  if (failed.length > 0) throw new Error(pick(MESSAGES).someFailed(nodes.length, failed));
}
