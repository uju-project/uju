import { pick, useMessages } from "@uju/board-ui/i18n";
import type { Job, Me } from "@/api/types";
import { Dialog } from "@/components/Dialog";
import { Muted, Notice } from "@/components/Page";
import { Button } from "@/components/ui/button";
import { isEnded, isMine } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import { folderKey } from "@/lib/paths";
import { JobList } from "./JobList";

const ko = {
  title: (count: number) => `작업 ${count}개를 같은 설정으로 다시 제출할까요?`,
  nothing: "다시 제출할 작업이 없습니다",
  body:
    "작업마다 원래 설정 그대로 새 작업을 만듭니다. 값을 고쳐서 제출하려면 작업을 하나만 골라 「다시 제출」을 누르세요.",
  skipped: "다음 작업은 뺍니다. 한 산출물 폴더에 두 작업이 동시에 쓰면 결과가 섞입니다.",
  notEnded: "아직 끝나지 않았습니다",
  sameFolder: (id: number) => `작업 ${id}번과 산출물 폴더가 같습니다`,
  others: (count: number, account: string) =>
    `다른 사람의 작업이 ${count}개 있습니다. 새 작업은 내 계정(${account})으로 실행하고, 결과는 원래 작업의 산출물 ` +
    "폴더에 씁니다.",
  leftovers: (count: number) =>
    `이전에 실행한 작업 ${count}개가 산출물 폴더에 결과를 남겼습니다. 덮어쓰지 않고 제출하면 그 작업의 새 작업은 첫 ` +
    "단계(구간 나누기)에서 「The output folder is not empty」로 실패합니다. 덮어쓰면 남은 결과 위에 새로 씁니다.",
  keep: "덮어쓰지 않고 제출",
  overwrite: (count: number) => `덮어쓰고 ${count}개 제출`,
  submit: (count: number) => `${count}개 제출`,
};
const en: typeof ko = {
  title: (count) => `Resubmit ${count} jobs with the same settings?`,
  nothing: "No job to resubmit",
  body:
    'Each job becomes a new job with its original settings. To change values first, select one job and press ' +
    '"Resubmit".',
  skipped: "These jobs are left out. Two jobs writing to one output folder at the same time mix their results.",
  notEnded: "Has not ended yet",
  sameFolder: (id) => `Same output folder as job ${id}`,
  others: (count, account) =>
    `${count} of these jobs belong to someone else. The new jobs run as your account (${account}) and write to the ` +
    "output folders of the original jobs.",
  leftovers: (count) =>
    `${count} jobs that ran before left results in their output folders. Without overwriting, the new job fails at ` +
    "its first step (splitting into pieces) because the output folder is not empty. Overwriting writes over the old " +
    "results.",
  keep: "Submit without overwriting",
  overwrite: (count) => `Overwrite and submit ${count}`,
  submit: (count) => `Submit ${count}`,
};
const MESSAGES = { ko, en };

interface ResubmitDialogProps {
  jobs: Job[];
  me: Me;
  onClose: () => void;
  /** `overwrite` 이면 산출물 폴더에 남은 결과 위에 씁니다. */
  onConfirm: (jobs: Job[], overwrite: boolean) => void;
}

/** 여러 작업을 같은 설정으로 다시 제출할지 확인하는 창입니다. */
export function ResubmitDialog({ jobs, me, onClose, onConfirm }: ResubmitDialogProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const { targets, skipped } = split(jobs);
  const count = targets.length;
  // 한 번이라도 시작한 작업은 산출물 폴더에 결과나 로그를 남깁니다.
  const leftovers = targets.filter((job) => job.started_at !== null).length;
  const others = targets.filter((job) => !isMine(job, me)).length;
  return (
    <Dialog
      title={count > 0 ? t.title(count) : t.nothing}
      onClose={onClose}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            {common.close}
          </Button>
          {leftovers > 0 && (
            <Button variant="outline" onClick={() => onConfirm(targets, false)}>
              {t.keep}
            </Button>
          )}
          {count > 0 && (
            <Button onClick={() => onConfirm(targets, leftovers > 0)} data-autofocus>
              {leftovers > 0 ? t.overwrite(count) : t.submit(count)}
            </Button>
          )}
        </>
      }
    >
      {count > 0 && <JobList rows={targets.map((job) => ({ job, note: job.out_dir }))} />}
      {skipped.length > 0 && (
        <>
          <Muted>{t.skipped}</Muted>
          <JobList rows={skipped} />
        </>
      )}
      {count > 0 && <Muted>{t.body}</Muted>}
      {others > 0 && <Notice tone="warning">{t.others(others, me.account)}</Notice>}
      {leftovers > 0 && <Notice tone="warning">{t.leftovers(leftovers)}</Notice>}
    </Dialog>
  );
}

/**
 * 다시 제출할 작업과 빼는 작업을 나눕니다. 끝나지 않은 작업과, 앞의 작업과 산출물 폴더가 같은 작업은 뺍니다. 둘 다 한
 * 산출물 폴더에 두 작업이 동시에 쓰게 됩니다.
 */
function split(jobs: Job[]) {
  const t = pick(MESSAGES);
  const targets: Job[] = [];
  const skipped: { job: Job; note: string }[] = [];
  for (const job of jobs) {
    const same = targets.find((target) => folderKey(target.out_dir) === folderKey(job.out_dir));
    if (!isEnded(job.state)) skipped.push({ job, note: t.notEnded });
    else if (same) skipped.push({ job, note: t.sameFolder(same.id) });
    else targets.push(job);
  }
  return { targets, skipped };
}
