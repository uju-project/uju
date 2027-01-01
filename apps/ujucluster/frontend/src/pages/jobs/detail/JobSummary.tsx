import { cn } from "@uju/board-ui/cn";
import { pick, useMessages } from "@uju/board-ui/i18n";
import type { JobDetail, Me, Task } from "@/api/types";
import { StateBadge, toneOf } from "@/components/StateBadge";
import type { Tone } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { useOpenSettings } from "@/hooks/useSettings";
import { elapsed, whenFull } from "@/lib/format";
import { canCancel, canChange, canRequeue, canRetry, isMine, requeueLabel } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import type { JobActions } from "../actions/useJobActions";
import { JobStages } from "./JobStages";
import { taskName } from "./tasks";

const ko = {
  summary: "결과 요약",
  startedAt: (at: string) => `${at} 시작`,
  soFar: (time: string) => `${time}째`,
  causes: "실패 사유",
  moreCauses: (count: number) => `사유가 다른 실패가 ${count}가지 더 있습니다. 아래 태스크 목록에서 봅니다.`,
  registerCredential: "자격 증명 등록",
  resubmitHint: "이 작업의 설정을 채운 제출 폼을 엽니다. 값을 고쳐서 제출할 수 있습니다.",
  cancel: "취소…",
  ownerOnly: "취소와 다시 실행은 소유자와 관리자만 할 수 있습니다.",
  queued: "노드 배정을 기다립니다.",
  credential: "자격 증명이 없거나 무효라서 중단했습니다.",
  credentialMine: "자격 증명을 등록하면 이어서 배정합니다.",
  credentialOwner: (owner: string) => `소유자(${owner})가 자격 증명을 등록해야 이어서 배정합니다.`,
  planning: "구간을 나누고 있습니다.",
  running: (done: number, total: number) => `구간 ${total}개 가운데 ${done}개를 계산했습니다.`,
  retrying: "실패한 계약을 다시 계산하고 있습니다.",
  merging: (total: number) => `구간 ${total}개를 모두 계산했고 산출물 폴더에 합치고 있습니다.`,
  canceling: "취소하고 있습니다. 실행 중인 구간이 모두 끝나면 「취소됨」으로 바뀝니다.",
  merged: (total: number) => `구간 ${total}개를 계산해 산출물 폴더에 합쳤습니다.`,
  unmerged: (total: number) => `구간 ${total}개를 계산했습니다(합치지 않음).`,
  partial: "산출물은 나왔지만 실패한 계약이 있습니다.",
  partialHint:
    "실패한 계약은 산출물 폴더의 shard.json(failed_policies)에 있습니다. 원인을 고친 뒤 「실패 계약 다시 계산」을 " +
    "누르면 그 계약만 다시 계산합니다.",
  failed: "실패했습니다.",
  failedHint:
    "원인을 고친 뒤 「실패 구간 다시 실행」을 누르면 실패하거나 실행하지 못한 구간만 다시 계산하고, 끝난 구간은 " +
    "그대로 둡니다. 산출물 폴더나 설정을 바꿔야 하면 「다시 제출」을 쓰세요.",
  canceled: "취소됐습니다.",
  canceledHint: "「남은 구간 이어서 실행」을 누르면 끝나지 않은 구간만 계산합니다.",
};
const en: typeof ko = {
  summary: "Result summary",
  startedAt: (at) => `Started ${at}`,
  soFar: (time) => `${time} so far`,
  causes: "Failure causes",
  moreCauses: (count) => `${count} more failures have other causes. See the task list below.`,
  registerCredential: "Register credential",
  resubmitHint: "Opens the submit form filled with this job's settings. You can change values before submitting.",
  cancel: "Cancel…",
  ownerOnly: "Only the owner and admins can cancel or rerun.",
  queued: "Waiting for nodes.",
  credential: "Stopped because the credential is missing or invalid.",
  credentialMine: "Register your credential and the job continues.",
  credentialOwner: (owner) => `The owner (${owner}) has to register a credential before the job continues.`,
  planning: "Splitting into pieces.",
  running: (done, total) => `${done} of ${total} pieces calculated.`,
  retrying: "Recalculating the failed policies.",
  merging: (total) => `All ${total} pieces are calculated. Merging into the output folder.`,
  canceling: "Canceling. The state becomes Canceled once the running pieces stop.",
  merged: (total) => `Calculated ${total} pieces and merged them into the output folder.`,
  unmerged: (total) => `Calculated ${total} pieces (not merged).`,
  partial: "The output is there, but some policies failed.",
  partialHint:
    'The failed policies are listed in shard.json (failed_policies) in the output folder. Fix the cause, then press ' +
    '"Recalculate failed policies" to recalculate only those.',
  failed: "The job failed.",
  failedHint:
    'Fix the cause, then press "Rerun failed pieces" to recalculate only the pieces that failed or did not run. ' +
    'Finished pieces stay as they are. To change the output folder or settings, use "Resubmit".',
  canceled: "The job was canceled.",
  canceledHint: 'Press "Resume remaining pieces" to calculate only the pieces that did not finish.',
};
const MESSAGES = { ko, en };

const BORDERS: Record<Tone, string> = {
  neutral: "border-border",
  active: "border-primary/40",
  success: "border-success/40",
  warning: "border-warning/50",
  danger: "border-destructive/50",
};

interface JobSummaryProps {
  job: JobDetail;
  tasks: Task[];
  me: Me;
  actions: JobActions;
  /** 태스크 목록에서 그 태스크의 출력을 폅니다. */
  onReveal: (taskId: number) => void;
}

/** 작업의 결과와 진행, 다음에 할 수 있는 동작입니다. */
export function JobSummary({ job, tasks, me, actions, onReveal }: JobSummaryProps) {
  const t = useMessages(MESSAGES);
  const { headline, hint } = describe(job, me);
  const time = elapsed(job);
  return (
    <section
      className={cn("flex flex-col gap-3 rounded-xl border bg-background p-4", BORDERS[toneOf(job.state)])}
      aria-label={t.summary}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <StateBadge state={job.state} hpc={job.hpc_label} />
        <span className="text-ui font-medium">{headline}</span>
        {time && (
          <span
            className="ml-auto shrink-0 text-meta tabular-nums text-muted-foreground"
            title={t.startedAt(whenFull(job.started_at))}
          >
            {job.ended_at ? time : t.soFar(time)}
          </span>
        )}
      </div>
      {/* 자격 증명이 필요한 작업의 메시지는 아래 안내와 같은 말입니다. */}
      {job.message && job.state !== "credential_required" && (
        <p className="whitespace-pre-wrap break-words text-ui">{job.message}</p>
      )}
      <Causes job={job} tasks={tasks} />
      <JobStages job={job} tasks={tasks} onReveal={onReveal} />
      {hint && <p className="text-meta text-muted-foreground">{hint}</p>}
      <Buttons job={job} me={me} actions={actions} />
    </section>
  );
}

/** 작업이 어떻게 됐는지(`headline`)와, 끝까지 되지 않았으면 누가 무엇을 하면 되는지(`hint`)입니다. */
function describe(job: JobDetail, me: Me): { headline: string; hint?: string } {
  const t = pick(MESSAGES);
  const { runs_done: done, runs_total: total } = job;
  switch (job.state) {
    case "queued":
      return { headline: t.queued };
    case "credential_required":
      return { headline: t.credential, hint: isMine(job, me) ? t.credentialMine : t.credentialOwner(job.owner) };
    case "running":
      if (job.tasks.some((task) => task.kind === "retry" && !task.ended_at)) return { headline: t.retrying };
      return { headline: total ? t.running(done, total) : t.planning };
    case "merging":
      return { headline: t.merging(total) };
    case "canceling":
      return { headline: t.canceling };
    case "finished":
      return { headline: job.merge ? t.merged(total) : t.unmerged(total) };
    case "partial":
      return { headline: t.partial, hint: t.partialHint };
    case "failed":
      return { headline: t.failed, hint: t.failedHint };
    case "canceled":
      return { headline: t.canceled, hint: t.canceledHint };
  }
}

/** 요약에 바로 보이는 실패 사유의 수입니다. */
const CAUSES_SHOWN = 3;

/** 태스크가 실패한 사유입니다. 사유가 같은 태스크는 하나로 묶고, 작업의 메시지에 이미 있는 사유는 뺍니다. */
function Causes({ job, tasks }: { job: JobDetail; tasks: Task[] }) {
  const t = useMessages(MESSAGES);
  const failed = tasks.filter((task) => task.state === "failed" && task.message && !job.message.includes(task.message));
  const messages = [...new Set(failed.map((task) => task.message))];
  if (messages.length === 0) return null;
  const rest = messages.length - CAUSES_SHOWN;
  return (
    <ul className="flex flex-col gap-1.5 rounded-lg bg-destructive/[0.07] px-3 py-2.5 text-ui" aria-label={t.causes}>
      {messages.slice(0, CAUSES_SHOWN).map((message) => (
        <li key={message} className="flex flex-col">
          <span className="text-meta font-medium text-destructive">
            {failed.filter((task) => task.message === message).map(taskName).join(", ")}
          </span>
          <span className="whitespace-pre-wrap break-words">{message}</span>
        </li>
      ))}
      {rest > 0 && <li className="text-meta text-muted-foreground">{t.moreCauses(rest)}</li>}
    </ul>
  );
}

function Buttons({ job, me, actions }: Pick<JobSummaryProps, "job" | "me" | "actions">) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const openSettings = useOpenSettings();
  const { busy } = actions;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {canRequeue(job, me) && (
        <Button disabled={busy} onClick={() => actions.requeue([job])}>
          {requeueLabel([job])}
        </Button>
      )}
      {canRetry(job, me) && (
        <Button disabled={busy} onClick={() => actions.retry([job])}>
          {common.retry}
        </Button>
      )}
      {job.state === "credential_required" && isMine(job, me) && (
        <Button onClick={() => openSettings("credential")}>{t.registerCredential}</Button>
      )}
      <Button variant="outline" disabled={busy} title={t.resubmitHint} onClick={() => actions.resubmit([job])}>
        {common.resubmit}
      </Button>
      {canCancel(job, me) && (
        <Button
          variant="outline"
          className="text-destructive"
          disabled={busy}
          onClick={() => actions.cancel([job])}
        >
          {t.cancel}
        </Button>
      )}
      {!canChange(job, me) && <span className="text-meta text-muted-foreground">{t.ownerOnly}</span>}
    </div>
  );
}
