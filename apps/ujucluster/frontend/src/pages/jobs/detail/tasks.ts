import { type Messages, pick } from "@uju/board-ui/i18n";
import type { Task } from "@/api/types";
import { toneOf } from "@/components/StateBadge";
import type { Tone } from "@/components/ui/badge";

const KINDS: Task["kind"][] = ["plan", "run", "merge", "retry"];

const KIND_LABELS: Messages<Record<Task["kind"], string>> = {
  ko: { plan: "구간 나누기", run: "구간", merge: "합치기", retry: "실패 계약 다시 계산" },
  en: { plan: "Split into pieces", run: "Piece", merge: "Merge", retry: "Recalculate failed policies" },
};

/** 실행하는 순서로 늘어놓은 태스크입니다. */
export const sortTasks = (tasks: Task[]): Task[] =>
  [...tasks].sort((a, b) => KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind) || a.index - b.index || a.id - b.id);

/** 태스크의 이름입니다. 여럿일 수 있는 구간과 재계산에는 번호를 붙입니다. */
export function taskName({ kind, index }: Task): string {
  const label = pick(KIND_LABELS)[kind];
  return kind === "run" || kind === "retry" ? `${label} ${index}` : label;
}

/** 끝났지만 계약 일부가 실패한 태스크인지입니다. `uju run` 은 이때 종료 코드 3 으로 끝납니다. */
export const isPartial = (task: Task): boolean => task.state === "finished" && task.exit_code === 3;

export const taskTone = (task: Task): Tone => (isPartial(task) ? "warning" : toneOf(task.state));

/** 태스크를 계산한 비율(0~1)입니다. 끝난 태스크는 실패했어도 1 입니다. */
export function progressOf(task: Task): number {
  if (task.state === "queued" || task.state === "dispatched") return 0;
  if (task.state !== "running") return 1;
  const [done, total] = task.progress.split("/").map(Number);
  return total ? Math.min(1, done / total) : 0;
}
