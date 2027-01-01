import { ChevronUp, X } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Job, Me } from "@/api/types";
import { Popover } from "@/components/Menu";
import { Button, IconButton } from "@/components/ui/button";
import { canCancel, canRequeue, canRetry, requeueLabel } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import type { JobActions } from "./actions/useJobActions";
import { PriorityItems } from "./JobMenu";

const ko = {
  toolbar: "고른 작업에 할 동작",
  selected: (count: number) => `${count}개 선택`,
  none: (condition: string) => `고른 작업 가운데 ${condition} 내 작업이 없습니다.`,
  some: (count: number, total: number) => `고른 ${total}개 가운데 ${count}개만 해당합니다.`,
  unfinished: "끝나지 않은",
  stopped: "실패했거나 취소된",
  partlyFailed: "계약 일부가 실패한",
  cancel: "취소",
  cancelHint: "확인 창에서 취소할 작업을 다시 보입니다.",
  priorityHint: "끝나지 않은 작업의 우선순위를 바꿉니다.",
  requeueHint: "끝나지 않은 구간만 다시 실행합니다. 끝난 구간은 그대로 둡니다.",
  retryHint: "실패한 계약만 다시 계산합니다.",
  clear: "선택 해제",
  clearHint: "선택 해제 (Esc)",
};
const en: typeof ko = {
  toolbar: "Actions for the selected jobs",
  selected: (count) => `${count} selected`,
  none: (condition) => `None of the selected jobs is a job of yours that ${condition}.`,
  some: (count, total) => `Only ${count} of the ${total} selected jobs apply.`,
  unfinished: "has not ended",
  stopped: "failed or was canceled",
  partlyFailed: "had some policies fail",
  cancel: "Cancel",
  cancelHint: "A confirmation shows the jobs to cancel.",
  priorityHint: "Changes the priority of jobs that have not ended.",
  requeueHint: "Reruns only the pieces that did not finish. Finished pieces stay as they are.",
  retryHint: "Recalculates only the failed policies.",
  clear: "Clear selection",
  clearHint: "Clear selection (Esc)",
};
const MESSAGES = { ko, en };

interface BulkBarProps {
  jobs: Job[];
  me: Me;
  actions: JobActions;
  onClear: () => void;
}

/** 고른 작업에 할 동작입니다. 목록의 아래쪽에 겹쳐 그립니다. 일부 작업에만 적용되는 동작에는 그 수를 적습니다. */
export function BulkBar({ jobs, me, actions, onClear }: BulkBarProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const cancelable = jobs.filter((job) => canCancel(job, me));
  const requeueable = jobs.filter((job) => canRequeue(job, me));
  const retryable = jobs.filter((job) => canRetry(job, me));
  const total = jobs.length;
  const some = ({ length }: Job[]) => length > 0 && length < total;
  const button = (targets: Job[], condition: string, hint: string) => ({
    size: "xs" as const,
    variant: "ghost" as const,
    disabled: targets.length === 0 || actions.busy,
    title: targets.length === 0 ? t.none(condition) : some(targets) ? `${t.some(targets.length, total)} ${hint}` : hint,
  });
  const count = (targets: Job[]) => some(targets) && ` ${targets.length}/${total}`;
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-4 z-10 flex justify-center px-3">
      <div
        role="toolbar"
        aria-label={t.toolbar}
        className={cn(
          "pointer-events-auto flex max-w-full flex-wrap items-center gap-1 rounded-2xl bg-popover px-2.5 py-2",
          "shadow-float",
        )}
      >
        <span className="px-2 text-ui font-semibold tabular-nums">{t.selected(total)}</span>
        <Divider />
        <Button
          {...button(cancelable, t.unfinished, t.cancelHint)}
          className="text-destructive"
          onClick={() => actions.cancel(jobs)}
        >
          {t.cancel}
          {count(cancelable)}
        </Button>
        <Popover
          side="top"
          align="start"
          trigger={(props) => (
            <Button {...button(cancelable, t.unfinished, t.priorityHint)} {...props}>
              {common.priority}
              {count(cancelable)} <ChevronUp />
            </Button>
          )}
        >
          {(close) => <PriorityItems jobs={cancelable} actions={actions} close={close} />}
        </Popover>
        <Button {...button(requeueable, t.stopped, t.requeueHint)} onClick={() => actions.requeue(jobs)}>
          {requeueLabel(requeueable)}
          {count(requeueable)}
        </Button>
        <Button {...button(retryable, t.partlyFailed, t.retryHint)} onClick={() => actions.retry(jobs)}>
          {common.retry}
          {count(retryable)}
        </Button>
        <Button size="xs" variant="ghost" disabled={actions.busy} onClick={() => actions.resubmit(jobs)}>
          {common.resubmit}
        </Button>
        <Divider />
        <IconButton label={t.clear} title={t.clearHint} onClick={onClear}>
          <X />
        </IconButton>
      </div>
    </div>
  );
}

function Divider() {
  return <span className="mx-1 h-5 w-px bg-border" aria-hidden />;
}
