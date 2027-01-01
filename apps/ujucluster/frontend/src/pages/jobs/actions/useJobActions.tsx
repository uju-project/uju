import { type ReactNode, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { pick } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import type { Job, Me } from "@/api/types";
import { useToast } from "@/components/Toast";
import { canCancel, canRequeue, canRetry, type Priority, priorityLabel, requeueLabel } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import { go, resubmitPath } from "@/lib/route";
import { CancelDialog } from "./CancelDialog";
import { ResubmitDialog } from "./ResubmitDialog";

const ko = {
  cancel: "취소",
  resubmit: "다시 제출",
  setPriority: (name: string) => `우선순위 「${name}」로 변경`,
  jobs: (count: number) => `작업 ${count}개`,
  done: (jobs: string, action: string) => `${jobs} ${action} 완료`,
  failed: (jobs: string, action: string, reason: string) => `${jobs} ${action} 실패: ${reason}`,
  partly: (jobs: string, action: string, done: number, failed: number) =>
    `${jobs} ${action}: ${done}개 완료, ${failed}개 실패`,
  submitted: (ids: string) => `새 작업 ${ids}번을 제출했습니다.`,
  someFailed: (count: number) => `${count}개는 실패했습니다.`,
  view: "보기",
};
const en: typeof ko = {
  cancel: "Cancel",
  resubmit: "Resubmit",
  setPriority: (name) => `Set priority to ${name}`,
  jobs: (count) => `${count} jobs`,
  done: (jobs, action) => `${jobs}: ${action} done`,
  failed: (jobs, action, reason) => `${jobs}: ${action} failed: ${reason}`,
  partly: (jobs, action, done, failed) => `${jobs}: ${action}: ${done} done, ${failed} failed`,
  submitted: (ids) => `Submitted new job ${ids}.`,
  someFailed: (count) => `${count} failed.`,
  view: "View",
};
const MESSAGES = { ko, en };

/**
 * 작업에 할 수 있는 동작입니다. 여러 작업을 넘기면 그 동작을 할 수 있는 작업에만 요청합니다. 끝나면 결과를 알립니다.
 */
export interface JobActions {
  /** 끝나지 않은 작업을 취소할지 확인 창에서 다시 확인합니다. */
  cancel: (jobs: Job[]) => void;
  /** 실패하거나 취소한 작업에서 끝나지 않은 구간만 다시 실행합니다. */
  requeue: (jobs: Job[]) => void;
  /** 실패한 계약만 다시 계산합니다. */
  retry: (jobs: Job[]) => void;
  setPriority: (jobs: Job[], priority: Priority) => void;
  /** 작업이 하나면 그 설정을 채운 제출 폼을 열고, 여럿이면 같은 설정으로 한꺼번에 제출할지 확인합니다. */
  resubmit: (jobs: Job[]) => void;
  /** 요청이 진행 중인지입니다. */
  busy: boolean;
  /** 확인 창입니다. 화면에 한 번 그립니다. */
  dialog: ReactNode;
}

interface Request {
  /** 결과에 적는 동작의 이름입니다. */
  action: string;
  jobs: Job[];
  send: (job: Job) => Promise<Job>;
  /** 새 작업을 만드는 동작인지입니다. 결과에 새 작업의 번호를 적습니다. */
  creates?: boolean;
}

interface JobActionHooks {
  /** 요청이 성공한 작업을 받습니다. */
  onDone: (jobs: Job[]) => void;
  /** 알림의 「보기」를 눌렀을 때 새로 만든 작업을 받습니다. */
  onShow: (created: Job[]) => void;
}

export function useJobActions(me: Me, { onDone, onShow }: JobActionHooks): JobActions {
  const client = useQueryClient();
  const toast = useToast();
  const [confirming, setConfirming] = useState<{ kind: "cancel" | "resubmit"; jobs: Job[] } | null>(null);
  const request = useMutation({
    mutationFn: sendAll,
    onSuccess: (outcome, sent) => {
      const { done, failed } = outcome;
      const created = sent.creates ? done.map(({ result }) => result) : [];
      toast(report(sent, outcome), {
        error: failed.length > 0,
        // 여러 작업의 실패는 어느 작업인지 적혀 있으므로 사용자가 닫을 때까지 남깁니다.
        sticky: failed.length > 0 && sent.jobs.length > 1,
        action: created.length > 0 ? { label: pick(MESSAGES).view, onClick: () => onShow(created) } : undefined,
      });
      onDone(done.map(({ job }) => job));
    },
    onSettled: () => client.invalidateQueries(),
  });
  const send = (action: string, jobs: Job[], sendOne: Request["send"], creates = false) => {
    setConfirming(null);
    if (jobs.length > 0) request.mutate({ action, jobs, send: sendOne, creates });
  };
  const close = () => setConfirming(null);
  return {
    cancel: (jobs) => setConfirming({ kind: "cancel", jobs: jobs.filter((job) => canCancel(job, me)) }),
    requeue(jobs) {
      const targets = jobs.filter((job) => canRequeue(job, me));
      send(requeueLabel(targets), targets, (job) => api.requeue(job.id));
    },
    retry(jobs) {
      const targets = jobs.filter((job) => canRetry(job, me));
      send(pick(COMMON).retry, targets, (job) => api.retry(job.id));
    },
    setPriority(jobs, priority) {
      const targets = jobs.filter((job) => canCancel(job, me) && job.priority !== priority);
      const action = pick(MESSAGES).setPriority(priorityLabel(priority));
      send(action, targets, (job) => api.setPriority(job.id, priority));
    },
    resubmit(jobs) {
      if (jobs.length === 1) go(resubmitPath(jobs[0].id));
      else setConfirming({ kind: "resubmit", jobs });
    },
    busy: request.isPending,
    dialog: (
      <>
        {confirming?.kind === "cancel" && (
          <CancelDialog
            jobs={confirming.jobs}
            onClose={close}
            onConfirm={() => send(pick(MESSAGES).cancel, confirming.jobs, (job) => api.cancel(job.id))}
          />
        )}
        {confirming?.kind === "resubmit" && (
          <ResubmitDialog
            jobs={confirming.jobs}
            me={me}
            onClose={close}
            onConfirm={(jobs, force) => send(pick(MESSAGES).resubmit, jobs, (job) => api.resubmit(job.id, force), true)}
          />
        )}
      </>
    ),
  };
}

interface Outcome {
  done: { job: Job; result: Job }[];
  failed: { job: Job; reason: string }[];
}

/**
 * 여러 작업에 같은 요청을 보냅니다. 일부가 실패해도 나머지에 보냅니다. 새 작업의 번호가 고른 순서를 따르도록 하나씩
 * 차례로 보냅니다.
 */
async function sendAll({ jobs, send }: Request): Promise<Outcome> {
  const outcome: Outcome = { done: [], failed: [] };
  for (const job of jobs) {
    try {
      outcome.done.push({ job, result: await send(job) });
    } catch (error) {
      outcome.failed.push({ job, reason: (error as Error).message });
    }
  }
  return outcome;
}

/** 요청의 결과를 적은 알림입니다. */
function report({ jobs, action, creates }: Request, { done, failed }: Outcome): string {
  const t = pick(MESSAGES);
  const common = pick(COMMON);
  const name = jobs.length === 1 ? common.job(jobs[0].id) : t.jobs(jobs.length);
  if (jobs.length === 1 && failed.length > 0) return t.failed(name, action, failed[0].reason);
  const reasons = failed.map(({ job, reason }) => `${common.job(job.id)}: ${reason}`);
  if (creates && done.length > 0) {
    const submitted = t.submitted(done.map(({ result }) => result.id).join(", "));
    return failed.length === 0 ? submitted : [`${submitted} ${t.someFailed(failed.length)}`, ...reasons].join("\n");
  }
  if (failed.length === 0) return t.done(name, action);
  return [t.partly(name, action, done.length, failed.length), ...reasons].join("\n");
}
