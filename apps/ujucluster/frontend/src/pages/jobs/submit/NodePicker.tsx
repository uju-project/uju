import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { ClusterNode } from "@/api/types";
import { Loadable, Muted } from "@/components/Page";
import { TONE_FILL, toneOf } from "@/components/StateBadge";
import { useNodes } from "@/hooks/queries";
import { stateLabel } from "@/lib/messages";

const ko = {
  none: "승인된 노드가 없습니다.",
  cores: (count: number | null) => `코어 ${count ?? "-"}`,
  runs: (jobId: number | null, task: string) => `작업 ${jobId} ${task}`,
  missingNode: "지워졌거나 승인되지 않은 노드입니다. 눌러서 빼세요.",
  missing: (names: string) => `지금 승인된 노드가 아닙니다: ${names}. 눌러서 빼야 제출할 수 있습니다.`,
};
const en: typeof ko = {
  none: "No approved nodes.",
  cores: (count) => `cores ${count ?? "-"}`,
  runs: (jobId, task) => `job ${jobId} ${task}`,
  missingNode: "This node was removed or is not approved. Click to remove it.",
  missing: (names) => `Not approved nodes now: ${names}. Click to remove them before submitting.`,
};
const MESSAGES = { ko, en };

interface NodePickerProps {
  picked: string[];
  onChange: (names: string[]) => void;
}

/** 승인된 노드를 이름으로 늘어놓고, 눌러서 고르게 합니다. */
export function NodePicker({ picked, onChange }: NodePickerProps) {
  const t = useMessages(MESSAGES);
  const nodes = useNodes();
  const toggle = (name: string) =>
    onChange(picked.includes(name) ? picked.filter((other) => other !== name) : [...picked, name].sort());
  return (
    <Loadable query={nodes}>
      {(data) => {
        const approved = data.filter((node) => node.approved);
        // 이전 작업에서 채워 온 노드가 그사이 지워졌을 수 있습니다. 조정자가 거절하므로 사용자가 먼저 빼게 합니다.
        const missing = picked.filter((name) => !approved.some((node) => node.name === name));
        return (
          <div className="flex flex-col gap-1.5">
            {approved.length === 0 && missing.length === 0 && <Muted>{t.none}</Muted>}
            <div className="flex flex-wrap gap-1.5">
              {approved.map((node) => (
                <NodeChip
                  key={node.name}
                  node={node}
                  picked={picked.includes(node.name)}
                  onClick={() => toggle(node.name)}
                />
              ))}
              {missing.map((name) => (
                <button
                  key={name}
                  type="button"
                  aria-pressed
                  title={t.missingNode}
                  className={cn(CHIP, "border-destructive/60 bg-destructive/10 text-destructive line-through")}
                  onClick={() => toggle(name)}
                >
                  {name}
                </button>
              ))}
            </div>
            {missing.length > 0 && (
              <span className="text-meta text-destructive">{t.missing(missing.join(", "))}</span>
            )}
          </div>
        );
      }}
    </Loadable>
  );
}

const CHIP = "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 font-mono text-meta transition-colors";

function NodeChip({ node, picked, onClick }: { node: ClusterNode; picked: boolean; onClick: () => void }) {
  const t = useMessages(MESSAGES);
  const state = stateLabel(node.status);
  const details = [state, t.cores(node.cores), node.task && t.runs(node.job_id, node.task)];
  const working = node.status === "available" || node.status === "busy";
  return (
    <button
      type="button"
      aria-pressed={picked}
      title={details.filter(Boolean).join(" · ")}
      className={cn(
        CHIP,
        picked
          ? "border-primary/60 bg-primary/10"
          : "border-border text-muted-foreground hover:bg-accent hover:text-foreground",
      )}
      onClick={onClick}
    >
      <span className={cn("h-1.5 w-1.5 rounded-full", TONE_FILL[toneOf(node.status)])} aria-hidden />
      {node.name}
      {!working && <span className="font-sans text-muted-foreground">{state}</span>}
    </button>
  );
}
