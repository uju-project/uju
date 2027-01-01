import { Badge, type BadgeTone } from "@uju/board-ui";
import type { State } from "@/api/types";
import { stateLabel } from "@/lib/messages";

const TONES: Record<State, BadgeTone> = {
  queued: "neutral",
  dispatched: "primary",
  running: "primary",
  merging: "primary",
  busy: "primary",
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

export const toneOf = (state: State): BadgeTone => TONES[state];

/** 진행 막대처럼 채워 그리는 부품의 색입니다. */
export const TONE_FILL: Record<BadgeTone, string> = {
  neutral: "bg-ink-muted/35",
  primary: "bg-primary",
  info: "bg-info",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
};

/** 작업, 태스크, 노드의 상태입니다. 툴팁에는 HPC Pack 이 부르는 이름을 적습니다. */
export function StateBadge({ state, hpc }: { state: State; hpc: string }) {
  return (
    <Badge tone={toneOf(state)} title={`HPC Pack: ${hpc}`}>
      {stateLabel(state)}
    </Badge>
  );
}
