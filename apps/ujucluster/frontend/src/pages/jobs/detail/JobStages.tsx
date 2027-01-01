import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { JobDetail, Task } from "@/api/types";
import { StateBadge, TONE_FILL } from "@/components/StateBadge";
import { elapsed, sliceText } from "@/lib/format";
import { isEnded } from "@/lib/jobs";
import { COMMON, stateLabel } from "@/lib/messages";
import { isPartial, progressOf, taskName, taskTone } from "./tasks";

const ko = {
  plan: "구간 나누기",
  planWaits: "대기",
  run: "구간 계산",
  runWaits: "구간을 나눈 뒤에 정해집니다",
  merge: "합치기",
  mergeWaits: "구간이 모두 끝나면 시작합니다",
  mergeSkipped: "실행하지 않았습니다",
  noMerge: "합치지 않는 작업입니다",
  retry: "다시 계산",
  noNode: "노드 미정",
};
const en: typeof ko = {
  plan: "Split",
  planWaits: "Queued",
  run: "Pieces",
  runWaits: "Known after the split",
  merge: "Merge",
  mergeWaits: "Starts when all pieces finish",
  mergeSkipped: "Did not run",
  noMerge: "This job does not merge",
  retry: "Recalculate",
  noNode: "no node yet",
};
const MESSAGES = { ko, en };

interface JobStagesProps {
  job: JobDetail;
  tasks: Task[];
  onReveal: (taskId: number) => void;
}

/** 작업의 단계마다 진행입니다. 구간을 나누고, 구간을 계산하고, 결과를 합칩니다. */
export function JobStages({ job, tasks, onReveal }: JobStagesProps) {
  const t = useMessages(MESSAGES);
  const of = (kind: Task["kind"]) => tasks.filter((task) => task.kind === kind);
  const retries = of("retry");
  const mergeWaits = !job.merge ? t.noMerge : isEnded(job.state) ? t.mergeSkipped : t.mergeWaits;
  return (
    <div className="grid grid-cols-[5.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-ui">
      <Stage label={t.plan}>
        <Tasks tasks={of("plan")} waits={t.planWaits} onReveal={onReveal} />
      </Stage>
      <Stage label={t.run}>
        <Pieces tasks={of("run")} percent={job.percent} waits={t.runWaits} onReveal={onReveal} />
      </Stage>
      <Stage label={t.merge}>
        <Tasks tasks={of("merge")} waits={mergeWaits} onReveal={onReveal} />
      </Stage>
      {retries.length > 0 && (
        <Stage label={t.retry}>
          <Tasks tasks={retries} waits="" onReveal={onReveal} />
        </Stage>
      )}
    </div>
  );
}

function Stage({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <span className="pt-0.5 text-meta text-muted-foreground">{label}</span>
      <div className="flex min-w-0 flex-col gap-1">{children}</div>
    </>
  );
}

interface TasksProps {
  tasks: Task[];
  /** 태스크가 아직 없을 때 적는 글입니다. */
  waits: string;
  onReveal: (taskId: number) => void;
}

function Tasks({ tasks, waits, onReveal }: TasksProps) {
  if (tasks.length === 0) return <span className="text-muted-foreground">{waits}</span>;
  return tasks.map((task) => (
    <button
      key={task.id}
      type="button"
      className="flex min-w-0 items-center gap-2 rounded text-left hover:underline"
      onClick={() => onReveal(task.id)}
    >
      <StateBadge state={task.state} hpc={task.hpc_label} />
      <span className="min-w-0 truncate text-meta text-muted-foreground">
        {[task.node, elapsed(task)].filter(Boolean).join(" · ")}
      </span>
    </button>
  ));
}

/** 구간마다의 진행 막대와, 상태마다 구간의 수입니다. */
function Pieces({ tasks, waits, percent, onReveal }: TasksProps & { percent: number | null }) {
  const { groups } = useMessages(COMMON);
  if (tasks.length === 0) return <span className="text-muted-foreground">{waits}</span>;
  const counts = new Map<string, number>();
  for (const task of tasks) {
    const label = isPartial(task) ? groups.partial : stateLabel(task.state);
    counts.set(label, (counts.get(label) ?? 0) + 1);
  }
  return (
    <>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(14px,1fr))] gap-[3px]">
        {tasks.map((task) => (
          <Piece key={task.id} task={task} onClick={() => onReveal(task.id)} />
        ))}
      </div>
      <span className="text-meta tabular-nums text-muted-foreground">
        {[...counts].map(([label, count]) => `${label} ${count}`).join(" · ")} · {percent}%
      </span>
    </>
  );
}

/** 실행을 시작한 구간이 보이도록 그리는 막대의 최소 비율입니다. */
const MIN_FILL = 0.08;

function Piece({ task, onClick }: { task: Task; onClick: () => void }) {
  const t = useMessages(MESSAGES);
  const name = taskName(task);
  const state = stateLabel(task.state);
  const progress = task.state === "running" ? ` ${task.progress}` : "";
  const fill = task.state === "running" ? Math.max(MIN_FILL, progressOf(task)) : progressOf(task);
  return (
    <button
      type="button"
      className="relative h-5 overflow-hidden rounded bg-muted hover:brightness-110"
      title={`${name} (${sliceText(task.slice)}) · ${task.node || t.noNode} · ${state}${progress}`}
      aria-label={`${name} ${state}`}
      onClick={onClick}
    >
      <span
        className={cn("absolute inset-y-0 left-0", TONE_FILL[taskTone(task)])}
        style={{ width: `${fill * 100}%` }}
      />
    </button>
  );
}
