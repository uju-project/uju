import type { MouseEvent } from "react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import type { AdminState, ClusterNode } from "@/api/types";
import { StateBadge } from "@/components/StateBadge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Segmented } from "@/components/ui/segmented";
import { useAction } from "@/hooks/queries";
import { gib, when } from "@/lib/format";
import { COMMON } from "@/lib/messages";
import { jobPath } from "@/lib/route";
import { ADMIN_STATES } from "./adminStates";

const ko = {
  select: (name: string) => `${name} 선택`,
  cores: "코어",
  memory: "메모리",
  agent: "에이전트",
  key: "키",
  seen: "응답",
  approve: "승인",
  setState: "상태 변경",
  adminState: (name: string) => `${name} 운영 상태`,
};
const en: typeof ko = {
  select: (name) => `Select ${name}`,
  cores: "Cores",
  memory: "Memory",
  agent: "agent",
  key: "Key",
  seen: "Seen",
  approve: "Approve",
  setState: "Change state",
  adminState: (name) => `Admin state of ${name}`,
};
const MESSAGES = { ko, en };

interface NodeCardProps {
  node: ClusterNode;
  /** 관리자이면 노드를 고르고 상태를 바꿀 수 있습니다. */
  admin: boolean;
  selected: boolean;
  onSelect: (event: MouseEvent) => void;
  /** 체크 상자를 눌렀을 때입니다. 키보드가 없는 기기에서는 이것으로 여럿을 고릅니다. */
  onToggle: () => void;
}

export function NodeCard({ node, admin, selected, onSelect, onToggle }: NodeCardProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const select = (event: MouseEvent) => {
    if (admin && !(event.target as HTMLElement).closest("a, button, label")) onSelect(event);
  };
  return (
    <div
      className={cn(
        "flex flex-col gap-1.5 rounded-xl border border-border bg-card p-4 text-ui transition-shadow",
        admin && "cursor-pointer select-none hover:shadow-sm",
        selected && "border-primary bg-primary/5 ring-1 ring-primary",
      )}
      onClick={select}
    >
      <div className="flex items-center gap-2">
        {admin && <Checkbox aria-label={t.select(node.name)} checked={selected} onChange={onToggle} />}
        <span className="flex-1 font-mono font-semibold">{node.name}</span>
        <StateBadge state={node.status} hpc={node.hpc_label} />
      </div>
      <div className="flex flex-col gap-1.5 text-meta text-muted-foreground">
        <span>
          {t.cores} {node.cores ?? "-"} · {t.memory} {gib(node.memory_available)}/{gib(node.memory_total)} GiB
        </span>
        <span>
          uju {node.uju_version || "-"} · {t.agent} {node.agent_version || "-"}
        </span>
        <span>
          {t.key} {node.key_storage || "-"} · {t.seen} {when(node.last_seen)}
        </span>
        {node.job_id !== null && (
          <span>
            <a className="font-medium text-primary hover:underline" href={jobPath(node.job_id)}>
              {common.job(node.job_id)} {node.task}
            </a>{" "}
            ({node.job_owner})
          </span>
        )}
      </div>
      {admin && <AdminControls node={node} />}
    </div>
  );
}

function AdminControls({ node }: { node: ClusterNode }) {
  const t = useMessages(MESSAGES);
  const states = useMessages(ADMIN_STATES);
  const approve = useAction(t.approve, () => api.approveNode(node.name));
  const change = useAction(t.setState, (state: AdminState) => api.setNodeState(node.name, state));
  return (
    <div className="mt-auto flex flex-wrap items-center gap-2 pt-2">
      {!node.approved && (
        <Button size="xs" onClick={() => approve.mutate(undefined)} disabled={approve.isPending}>
          {t.approve}
        </Button>
      )}
      <Segmented
        size="xs"
        label={t.adminState(node.name)}
        value={node.admin_state}
        options={states}
        disabled={change.isPending}
        onChange={change.mutate}
      />
    </div>
  );
}
