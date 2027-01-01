import { useMessages } from "@uju/board-ui/i18n";
import type { Job } from "@/api/types";
import { Dialog } from "@/components/Dialog";
import { Muted } from "@/components/Page";
import { Button } from "@/components/ui/button";
import { stateLabel } from "@/lib/messages";
import { JobList } from "./JobList";

const ko = {
  titleOne: (id: number) => `작업 ${id}번을 취소할까요?`,
  titleMany: (count: number) => `작업 ${count}개를 취소할까요?`,
  body:
    "실행 중인 구간은 바로 중단하고 대기 중인 구간은 실행하지 않습니다. 이미 끝난 구간의 결과는 남으므로, 나중에 " +
    "「남은 구간 이어서 실행」으로 남은 구간만 계산할 수 있습니다.",
  keep: "그대로 두기",
  confirmOne: "작업 취소",
  confirmMany: (count: number) => `${count}개 취소`,
};
const en: typeof ko = {
  titleOne: (id) => `Cancel job ${id}?`,
  titleMany: (count) => `Cancel ${count} jobs?`,
  body:
    'Running pieces stop at once and queued pieces do not start. Results of finished pieces stay, so "Resume ' +
    'remaining pieces" can calculate only the rest later.',
  keep: "Don't cancel",
  confirmOne: "Cancel job",
  confirmMany: (count) => `Cancel ${count}`,
};
const MESSAGES = { ko, en };

interface CancelDialogProps {
  jobs: Job[];
  onClose: () => void;
  onConfirm: () => void;
}

export function CancelDialog({ jobs, onClose, onConfirm }: CancelDialogProps) {
  const t = useMessages(MESSAGES);
  const only = jobs.length === 1;
  return (
    <Dialog
      title={only ? t.titleOne(jobs[0].id) : t.titleMany(jobs.length)}
      onClose={onClose}
      footer={
        <>
          <Button variant="outline" onClick={onClose}>
            {t.keep}
          </Button>
          <Button variant="destructive" onClick={onConfirm} data-autofocus>
            {only ? t.confirmOne : t.confirmMany(jobs.length)}
          </Button>
        </>
      }
    >
      <JobList rows={jobs.map((job) => ({ job, note: stateLabel(job.state) }))} />
      <Muted>{t.body}</Muted>
    </Dialog>
  );
}
