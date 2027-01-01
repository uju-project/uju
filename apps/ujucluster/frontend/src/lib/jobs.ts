// 작업을 상태로 나누는 묶음과, 사용자가 작업에 할 수 있는 동작입니다. 조정자가 같은 규칙으로 다시 확인합니다.
import { pick } from "@uju/board-ui/i18n";
import type { Job, JobState, Me } from "@/api/types";
import { COMMON } from "@/lib/messages";

// =============================================================================
// 상태
// =============================================================================

/** 더 진행하지 않는 상태인지입니다. */
export const isEnded = (state: JobState): boolean => ["finished", "partial", "failed", "canceled"].includes(state);

/** 목록 위의 필터가 쓰는 상태의 묶음입니다. 이름은 `COMMON.groups` 에 있습니다. */
export type StateGroup = "active" | "finished" | "partial" | "failed" | "canceled";

export const STATE_GROUPS: StateGroup[] = ["active", "finished", "partial", "failed", "canceled"];

export const groupOf = ({ state }: Job): StateGroup =>
  state === "finished" || state === "partial" || state === "failed" || state === "canceled" ? state : "active";

// =============================================================================
// 우선순위
// =============================================================================

/** 우선순위 다섯 단계입니다. 높은 것부터 적습니다. 조정자와 주고받는 값이고 HPC Pack 의 이름과 같습니다. */
export const PRIORITIES = ["Highest", "AboveNormal", "Normal", "BelowNormal", "Lowest"] as const;

export type Priority = (typeof PRIORITIES)[number];

const PRIORITY_LABELS: Record<"ko" | "en", Record<Priority, string>> = {
  ko: { Highest: "가장 높음", AboveNormal: "높음", Normal: "보통", BelowNormal: "낮음", Lowest: "가장 낮음" },
  en: {
    Highest: "Highest",
    AboveNormal: "Above normal",
    Normal: "Normal",
    BelowNormal: "Below normal",
    Lowest: "Lowest",
  },
};

export const priorityLabel = (priority: Priority): string => pick(PRIORITY_LABELS)[priority];

// =============================================================================
// 할 수 있는 동작
// =============================================================================

export const isMine = (job: Job, me: Me): boolean => job.owner === me.account.toLowerCase();

/** 이 사용자가 작업을 바꿀 수 있는지입니다. 소유자와 관리자가 바꿀 수 있습니다. */
export const canChange = (job: Job, me: Me): boolean => me.admin || isMine(job, me);

/** 취소하거나 우선순위를 바꿀 수 있는지입니다. */
export const canCancel = (job: Job, me: Me): boolean => canChange(job, me) && !isEnded(job.state);

/** 실패하거나 취소한 구간만 다시 실행할 수 있는지입니다. */
export const canRequeue = (job: Job, me: Me): boolean =>
  canChange(job, me) && (job.state === "failed" || job.state === "canceled");

/** 실패한 계약만 다시 계산할 수 있는지입니다. */
export const canRetry = (job: Job, me: Me): boolean => canChange(job, me) && job.state === "partial";

/** 끝나지 않은 구간을 다시 실행하는 동작의 이름입니다. 취소한 작업에는 실패한 구간이 없으므로 다르게 부릅니다. */
export const requeueLabel = (jobs: Job[]): string => {
  const t = pick(COMMON);
  return jobs.length > 0 && jobs.every((job) => job.state === "canceled") ? t.resume : t.requeue;
};

/** `작업 12 「이름」` 입니다. */
export const jobTitle = (job: Job): string => pick(COMMON).jobTitle(job.id, job.name);
