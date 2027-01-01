import { useRef, useState } from "react";
import { ChevronDown, ChevronUp } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { JobDetail, Me } from "@/api/types";
import { Loadable } from "@/components/Page";
import { type PanelFrame, PanelTitle, SidePanel } from "@/components/SidePanel";
import { IconButton } from "@/components/ui/button";
import { useJob } from "@/hooks/queries";
import { COMMON } from "@/lib/messages";
import type { JobActions } from "../actions/useJobActions";
import { JobFacts } from "./JobFacts";
import { JobSummary } from "./JobSummary";
import { TaskRow } from "./TaskRow";
import { sortTasks } from "./tasks";

const ko = {
  up: "위 작업",
  upKey: "위 작업 (↑)",
  down: "아래 작업",
  downKey: "아래 작업 (↓)",
  tasks: "태스크",
  tasksTitle: (count: number) => `태스크 ${count}개 · 줄을 누르면 출력을 봅니다`,
};
const en: typeof ko = {
  up: "Previous job",
  upKey: "Previous job (↑)",
  down: "Next job",
  downKey: "Next job (↓)",
  tasks: "Tasks",
  tasksTitle: (count) => `${count} tasks · click a row to see its output`,
};
const MESSAGES = { ko, en };

interface JobPanelProps {
  id: number;
  me: Me;
  actions: JobActions;
  frame: PanelFrame;
  /** 목록에서 위와 아래에 있는 작업을 엽니다. 그 작업이 없으면 `undefined` 입니다. */
  onUp?: () => void;
  onDown?: () => void;
}

/** 작업의 상세입니다. */
export function JobPanel({ id, me, actions, frame, onUp, onDown }: JobPanelProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const job = useJob(id);
  // 다른 작업으로 바꾸면 새 작업이 올 때까지 이전 작업이 남아 있습니다. 그동안은 이름을 비우고 본문을 흐리게 그립니다.
  const arrived = job.data?.id === id;
  const name = arrived ? job.data?.name : undefined;
  return (
    <SidePanel
      frame={frame}
      closeHint={common.closeEsc}
      title={
        <div className="flex min-w-0 items-center gap-2">
          <span className="shrink-0 text-ui tabular-nums text-muted-foreground">{common.job(id)}</span>
          <PanelTitle title={name}>{name}</PanelTitle>
        </div>
      }
      actions={
        <>
          <IconButton label={t.up} title={t.upKey} disabled={!onUp} onClick={onUp}>
            <ChevronUp />
          </IconButton>
          <IconButton label={t.down} title={t.downKey} disabled={!onDown} onClick={onDown}>
            <ChevronDown />
          </IconButton>
        </>
      }
    >
      <Loadable query={job}>
        {(data) => (
          <div className={cn("transition-opacity", !arrived && "pointer-events-none opacity-50")}>
            <JobView key={data.id} job={data} me={me} actions={actions} />
          </div>
        )}
      </Loadable>
    </SidePanel>
  );
}

function JobView({ job, me, actions }: { job: JobDetail; me: Me; actions: JobActions }) {
  const t = useMessages(MESSAGES);
  const tasks = sortTasks(job.tasks);
  // 실패한 태스크는 원인을 바로 볼 수 있게 처음부터 폅니다.
  const [opened, setOpened] = useState<number[]>(() =>
    tasks.filter((task) => task.state === "failed").map((task) => task.id),
  );
  const list = useRef<HTMLUListElement>(null);
  const toggle = (id: number) =>
    setOpened(opened.includes(id) ? opened.filter((other) => other !== id) : [...opened, id]);
  const reveal = (id: number) => {
    setOpened([...opened, id]);
    const row = list.current?.children[tasks.findIndex((task) => task.id === id)];
    row?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };
  return (
    <div className="flex flex-col gap-6 px-5 py-5">
      <JobSummary job={job} tasks={tasks} me={me} actions={actions} onReveal={reveal} />
      <JobFacts job={job} me={me} actions={actions} />
      <section aria-label={t.tasks} className="flex flex-col gap-2">
        <h2 className="text-meta font-semibold text-muted-foreground">{t.tasksTitle(tasks.length)}</h2>
        <ul ref={list} className="overflow-hidden rounded-xl border border-border">
          {tasks.map((task) => (
            <TaskRow key={task.id} task={task} open={opened.includes(task.id)} onToggle={() => toggle(task.id)} />
          ))}
        </ul>
      </section>
    </div>
  );
}
