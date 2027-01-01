import { useMessages } from "@uju/board-ui/i18n";
import type { Job, Me } from "@/api/types";
import { MenuItem, MenuLabel, MenuSeparator } from "@/components/Menu";
import { canCancel, canRequeue, canRetry, jobTitle, PRIORITIES, priorityLabel, requeueLabel } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import type { JobActions } from "./actions/useJobActions";

const ko = {
  subset: (count: number, total: number) => `${total}개 중 ${count}개`,
  selected: (count: number) => `고른 작업 ${count}개`,
  open: "상세 열기",
  resubmitMany: (count: number) => `${count}개 다시 제출…`,
  cancel: "취소…",
};
const en: typeof ko = {
  subset: (count, total) => `${count} of ${total}`,
  selected: (count) => `${count} selected jobs`,
  open: "Open details",
  resubmitMany: (count) => `Resubmit ${count}…`,
  cancel: "Cancel…",
};
const MESSAGES = { ko, en };

interface JobMenuItemsProps {
  jobs: Job[];
  me: Me;
  actions: JobActions;
  onOpen: (job: Job) => void;
  close: () => void;
}

/** 작업의 오른쪽 클릭 메뉴입니다. 할 수 없는 동작은 흐리게 그리고, 일부 작업에만 적용되는 동작에는 그 수를 적습니다. */
export function JobMenuItems({ jobs, me, actions, onOpen, close }: JobMenuItemsProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const only = jobs.length === 1 ? jobs[0] : null;
  const cancelable = jobs.filter((job) => canCancel(job, me));
  const requeueable = jobs.filter((job) => canRequeue(job, me));
  const retryable = jobs.filter((job) => canRetry(job, me));
  const subset = ({ length }: Job[]) =>
    length > 0 && length < jobs.length ? t.subset(length, jobs.length) : undefined;
  const item = (targets: Job[], run: (jobs: Job[]) => void) => ({
    disabled: targets.length === 0,
    hint: subset(targets),
    onSelect: () => {
      close();
      run(jobs);
    },
  });
  return (
    <>
      <MenuLabel>{only ? jobTitle(only) : t.selected(jobs.length)}</MenuLabel>
      {only && <MenuItem {...item(jobs, () => onOpen(only))}>{t.open}</MenuItem>}
      <MenuItem {...item(jobs, actions.resubmit)}>{only ? common.resubmit : t.resubmitMany(jobs.length)}</MenuItem>
      <MenuSeparator />
      <MenuItem {...item(cancelable, actions.cancel)} danger>
        {t.cancel}
      </MenuItem>
      <MenuItem {...item(requeueable, actions.requeue)}>{requeueLabel(requeueable)}</MenuItem>
      <MenuItem {...item(retryable, actions.retry)}>{common.retry}</MenuItem>
      <MenuSeparator />
      <MenuLabel>
        {common.priority} {subset(cancelable) && `(${subset(cancelable)})`}
      </MenuLabel>
      <PriorityItems jobs={cancelable} actions={actions} close={close} />
    </>
  );
}

/** 우선순위를 바꾸는 항목입니다. `jobs` 의 우선순위가 모두 같으면 그 항목에 표시합니다. */
export function PriorityItems({ jobs, actions, close }: Pick<JobMenuItemsProps, "jobs" | "actions" | "close">) {
  const priorities = new Set(jobs.map((job) => job.priority));
  return PRIORITIES.map((priority) => (
    <MenuItem
      key={priority}
      checked={priorities.size === 1 && priorities.has(priority)}
      disabled={jobs.length === 0}
      onSelect={() => {
        close();
        actions.setPriority(jobs, priority);
      }}
    >
      {priorityLabel(priority)}
    </MenuItem>
  ));
}
