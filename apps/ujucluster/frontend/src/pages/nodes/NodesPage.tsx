import type { MouseEvent } from "react";
import { useMessages } from "@uju/board-ui/i18n";
import type { ClusterNode, Me } from "@/api/types";
import { Loadable, Muted, Page } from "@/components/Page";
import { useNodes } from "@/hooks/queries";
import { useSelection } from "@/hooks/useSelection";
import { stateLabel } from "@/lib/messages";
import { BulkBar } from "./BulkBar";
import { NodeCard } from "./NodeCard";

const ko = {
  title: "노드",
  empty: "등록된 노드가 없습니다. 노드에서 에이전트를 실행하면 승인 대기로 나타납니다.",
  total: (count: number) => `전체 ${count}대`,
};
const en: typeof ko = {
  title: "Nodes",
  empty: "No nodes are registered. A node appears as awaiting approval once its agent runs.",
  total: (count) => `${count} in total`,
};
const MESSAGES = { ko, en };

/** 노드의 현황입니다. 관리자는 노드를 승인하고 온라인, 드레인, 오프라인으로 바꿉니다. */
export function NodesPage({ me }: { me: Me }) {
  const t = useMessages(MESSAGES);
  const nodes = useNodes();
  return (
    <Page title={t.title}>
      <Loadable query={nodes}>
        {(loaded) => (loaded.length === 0 ? <Muted>{t.empty}</Muted> : <Nodes nodes={loaded} me={me} />)}
      </Loadable>
    </Page>
  );
}

/**
 * 카드를 누르면 그 노드만 고릅니다. Ctrl(⌘) 을 누른 채로는 하나씩 더하거나 빼고, Shift 를 누른 채로는 범위를 고릅니다.
 */
function Nodes({ nodes, me }: { nodes: ClusterNode[]; me: Me }) {
  const t = useMessages(MESSAGES);
  const selection = useSelection(nodes.map((node) => node.name));
  const { picked } = selection;
  const counts = new Map<string, number>();
  for (const node of nodes) {
    const label = stateLabel(node.status);
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  const select = (name: string, event: MouseEvent) => {
    const adding = event.ctrlKey || event.metaKey;
    if (event.shiftKey) selection.pickTo(name, { keep: adding });
    else if (adding) selection.toggle(name);
    else {
      selection.anchorAt(name);
      selection.pick(picked.size === 1 && picked.has(name) ? [] : [name]);
    }
  };
  return (
    <>
      <Muted>
        {[...counts].map(([label, count]) => `${label} ${count}`).join(" · ")} · {t.total(nodes.length)}
      </Muted>
      {me.admin && <BulkBar nodes={nodes} selection={selection} />}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(17rem,1fr))] gap-3">
        {nodes.map((node) => (
          <NodeCard
            key={node.name}
            node={node}
            admin={me.admin}
            selected={picked.has(node.name)}
            onSelect={(event) => select(node.name, event)}
            onToggle={() => selection.toggle(node.name)}
          />
        ))}
      </div>
    </>
  );
}
