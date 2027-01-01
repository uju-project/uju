import { useMessages } from "@uju/board-ui/i18n";
import type { Job, Me } from "@/api/types";
import { Loadable } from "@/components/Page";
import { type PanelFrame, PanelTitle, SidePanel } from "@/components/SidePanel";
import { useJob } from "@/hooks/queries";
import { COMMON } from "@/lib/messages";
import { SubmitForm } from "./SubmitForm";

const ko = { edit: (id: number) => `작업 ${id}번을 고쳐서 다시 제출` };
const en: typeof ko = { edit: (id) => `Edit and resubmit job ${id}` };
const MESSAGES = { ko, en };

interface SubmitPanelProps {
  me: Me;
  /** 설정을 채워 올 작업의 번호입니다. 새 작업이면 `null` 입니다. */
  from: number | null;
  /** 지금 목록에 있는 작업입니다. */
  recent: Job[];
  frame: PanelFrame;
}

/** 작업을 제출하는 패널입니다. */
export function SubmitPanel({ me, from, recent, frame }: SubmitPanelProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const form = { me, recent, onClose: frame.onClose };
  return (
    <SidePanel
      frame={frame}
      closeHint={common.close}
      title={<PanelTitle>{from === null ? common.newJob : t.edit(from)}</PanelTitle>}
    >
      {from === null ? <SubmitForm {...form} /> : <FilledForm {...form} from={from} />}
    </SidePanel>
  );
}

function FilledForm({ from, ...form }: { from: number; me: Me; recent: Job[]; onClose: () => void }) {
  return (
    <Loadable query={useJob(from)}>
      {/* `useJob` 은 이 작업이 올 때까지 직전에 본 작업을 줍니다. */}
      {(job) => job.id === from && <SubmitForm {...form} source={job} />}
    </Loadable>
  );
}
