import { ChevronRight } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Task } from "@/api/types";
import { CopyButton } from "@/components/CopyButton";
import { StateBadge } from "@/components/StateBadge";
import { elapsed, sliceText, when, whenFull } from "@/lib/format";
import { taskName } from "./tasks";

const ko = {
  noNode: "노드 미정",
  attempt: (count: number) => `시도 ${count}`,
  progress: (progress: string) => `진행 ${progress}`,
  started: "시작",
  ended: "종료",
  exitCode: "종료 코드",
  requeued: "다시 실행을 기다리고 있습니다. 아래는 이전 시도의 출력입니다.",
  notRun: "아직 실행하지 않았습니다.",
  noOutput: "받은 출력이 없습니다.",
  fullLog: "전체 출력",
  logPath: "로그 파일 경로",
};
const en: typeof ko = {
  noNode: "no node yet",
  attempt: (count) => `attempt ${count}`,
  progress: (progress) => `progress ${progress}`,
  started: "Started",
  ended: "Ended",
  exitCode: "Exit code",
  requeued: "Waiting to run again. Below is the output of the previous attempt.",
  notRun: "Has not run yet.",
  noOutput: "No output received.",
  fullLog: "Full output",
  logPath: "log file path",
};
const MESSAGES = { ko, en };

interface TaskRowProps {
  task: Task;
  open: boolean;
  onToggle: () => void;
}

/** 태스크 한 줄입니다. 누르면 출력을 폅니다. */
export function TaskRow({ task, open, onToggle }: TaskRowProps) {
  const t = useMessages(MESSAGES);
  return (
    <li className="border-b border-border last:border-b-0">
      {/* button 안의 글자는 선택할 수 없어 div 로 만듭니다. 글자를 선택한 클릭으로는 펴지 않습니다. */}
      <div
        role="button"
        tabIndex={0}
        aria-expanded={open}
        className={cn(
          "grid cursor-pointer grid-cols-[1rem_minmax(0,1fr)_auto] items-center gap-x-2 px-3 py-2 text-ui",
          "focus-inset hover:bg-accent/50 focus-visible:bg-accent/50",
        )}
        onClick={() => {
          if (!window.getSelection()?.toString()) onToggle();
        }}
        onKeyDown={(event) => {
          if (event.key !== "Enter" && event.key !== " ") return;
          event.preventDefault();
          onToggle();
        }}
      >
        <ChevronRight className={cn("h-3.5 w-3.5 text-muted-foreground transition-transform", open && "rotate-90")} />
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-meta text-muted-foreground">
          <span className="text-ui font-medium text-foreground">{taskName(task)}</span>
          {task.slice && <span className="font-mono">{sliceText(task.slice)}</span>}
          <span>{task.node || t.noNode}</span>
          {task.attempt > 1 && <span>{t.attempt(task.attempt)}</span>}
          {task.state === "running" && task.progress && (
            <span className="tabular-nums">{t.progress(task.progress)}</span>
          )}
        </span>
        <span className="flex shrink-0 items-center gap-2">
          <span className="text-meta tabular-nums text-muted-foreground">{elapsed(task)}</span>
          <StateBadge state={task.state} hpc={task.hpc_label} />
        </span>
        {task.message && (
          <span className="col-start-2 col-end-4 whitespace-pre-wrap break-words text-meta text-muted-foreground">
            {task.message}
          </span>
        )}
      </div>
      {open && <Output task={task} />}
    </li>
  );
}

function Output({ task }: { task: Task }) {
  const t = useMessages(MESSAGES);
  const queued = task.state === "queued";
  const note = task.log_tail ? queued && t.requeued : queued ? t.notRun : t.noOutput;
  return (
    <div
      className={cn(
        "flex flex-col gap-2 border-t border-border bg-background px-3 py-2.5",
        "text-meta text-muted-foreground",
      )}
    >
      <div className="flex flex-wrap gap-x-4 gap-y-0.5 tabular-nums">
        <span>
          {task.kind} {task.index}
        </span>
        <span title={whenFull(task.started_at)}>
          {t.started} {when(task.started_at)}
        </span>
        <span title={whenFull(task.ended_at)}>
          {t.ended} {when(task.ended_at)}
        </span>
        <span>{t.attempt(task.attempt)}</span>
        <span>
          {t.exitCode} {task.exit_code ?? "-"}
        </span>
      </div>
      {note && <p>{note}</p>}
      {task.log_tail && (
        <pre className="max-h-80 overflow-auto rounded-lg border border-border bg-card p-2.5 font-mono text-foreground">
          {task.log_tail}
        </pre>
      )}
      <div className="flex min-w-0 items-start gap-1">
        <span className="shrink-0">{t.fullLog}</span>
        <span className="min-w-0 break-all font-mono">{task.log}</span>
        <CopyButton text={task.log} label={t.logPath} />
      </div>
    </div>
  );
}
