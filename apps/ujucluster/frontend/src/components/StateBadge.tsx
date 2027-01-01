import type { State } from "@/api/types";
import { Badge, type Tone } from "@/components/ui/badge";
import { stateLabel } from "@/lib/messages";

const TONES: Record<State, Tone> = {
  queued: "neutral",
  dispatched: "active",
  running: "active",
  merging: "active",
  busy: "active",
  finished: "success",
  available: "success",
  partial: "warning",
  canceling: "warning",
  credential_required: "warning",
  draining: "warning",
  pending: "warning",
  borrowing: "warning",
  failed: "danger",
  unreachable: "danger",
  mismatch: "danger",
  canceled: "neutral",
  offline: "neutral",
  hpcpack: "neutral",
  returning: "neutral",
};

export const toneOf = (state: State): Tone => TONES[state];

/** 진행 막대처럼 채워 그리는 부품의 색입니다. */
export const TONE_FILL: Record<Tone, string> = {
  neutral: "bg-muted-foreground/35",
  active: "bg-primary",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-destructive",
};

/** 작업, 태스크, 노드의 상태입니다. 툴팁에는 HPC Pack 이 부르는 이름을 적습니다. */
export function StateBadge({ state, hpc }: { state: State; hpc: string }) {
  return (
    <Badge tone={toneOf(state)} title={`HPC Pack: ${hpc}`}>
      {stateLabel(state)}
    </Badge>
  );
}
