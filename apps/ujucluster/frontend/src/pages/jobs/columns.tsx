import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";
import { pick } from "@uju/board-ui/i18n";
import type { Job } from "@/api/types";
import { StateBadge, TONE_FILL, toneOf } from "@/components/StateBadge";
import { elapsed, elapsedSeconds, when, whenFull } from "@/lib/format";
import { groupOf, PRIORITIES, priorityLabel, STATE_GROUPS } from "@/lib/jobs";
import { stateLabel } from "@/lib/messages";

const ko = {
  columns: {
    id: "번호",
    name: "이름",
    state: "상태",
    progress: "진행",
    owner: "소유자",
    priority: "우선순위",
    created: "제출",
    started: "시작",
    ended: "종료",
    elapsed: "걸린 시간",
    nodes: "노드",
    uju: "uju 버전",
    work_dir: "작업 폴더",
    out_dir: "산출물 폴더",
    message: "메시지",
  },
  nodeCount: (count: number) => `${count}대`,
  namedNodes: "지정",
};
const en: typeof ko = {
  columns: {
    id: "No.",
    name: "Name",
    state: "State",
    progress: "Progress",
    owner: "Owner",
    priority: "Priority",
    created: "Submitted",
    started: "Started",
    ended: "Ended",
    elapsed: "Elapsed",
    nodes: "Nodes",
    uju: "uju version",
    work_dir: "Work folder",
    out_dir: "Output folder",
    message: "Message",
  },
  nodeCount: (count) => `${count}`,
  namedNodes: "named",
};
const MESSAGES = { ko, en };

export interface JobColumn {
  key: keyof typeof ko.columns;
  /** 처음에는 숨기는 컬럼인지입니다. */
  hidden?: boolean;
  /** 숨길 수 없는 컬럼인지입니다. */
  locked?: boolean;
  /** 오름차순 비교입니다. */
  compare: (a: Job, b: Job) => number;
  cell: (job: Job) => ReactNode;
  /** 이 컬럼의 셀(`td`)에 더할 클래스입니다. */
  className?: string;
}

export const columnLabel = ({ key }: JobColumn): string => pick(MESSAGES).columns[key];

const byNumber = (value: (job: Job) => number | null) => (a: Job, b: Job) => (value(a) ?? -1) - (value(b) ?? -1);
const byText = (value: (job: Job) => string) => (a: Job, b: Job) => value(a).localeCompare(value(b), "ko");

/** 고를 수 있는 컬럼입니다. 표에도 이 순서로 그립니다. */
export const JOB_COLUMNS: JobColumn[] = [
  {
    key: "id",
    locked: true,
    compare: byNumber((job) => job.id),
    cell: (job) => <span className="tabular-nums text-muted-foreground">{job.id}</span>,
  },
  {
    key: "name",
    compare: byText((job) => job.name),
    cell: (job) => (
      // 목록이 좁으면 이름을 줄여 상태가 화면 안에 남게 합니다. 폭의 기준은 `JobsPage` 의 container-type 입니다.
      <span
        className={cn(
          "block max-w-[18rem] truncate font-medium",
          "[@container(max-width:760px)]:max-w-[12rem] [@container(max-width:560px)]:!max-w-[8.5rem]",
        )}
        title={job.name}
      >
        {job.name}
      </span>
    ),
  },
  {
    key: "state",
    compare: (a, b) =>
      STATE_GROUPS.indexOf(groupOf(a)) - STATE_GROUPS.indexOf(groupOf(b)) ||
      stateLabel(a.state).localeCompare(stateLabel(b.state), "ko"),
    cell: (job) => <StateBadge state={job.state} hpc={job.hpc_label} />,
  },
  { key: "progress", compare: byNumber((job) => job.percent), cell: (job) => <Progress job={job} /> },
  {
    key: "owner",
    compare: byText((job) => job.owner),
    // 도메인은 한 조직 안에서 모두 같으므로 툴팁에만 적습니다.
    cell: (job) => <span title={job.owner}>{job.owner.split("\\").at(-1)}</span>,
  },
  {
    key: "priority",
    compare: byNumber((job) => -PRIORITIES.indexOf(job.priority)),
    cell: (job) => (
      <span className={job.priority === "Normal" ? "text-muted-foreground" : "font-medium"}>
        {priorityLabel(job.priority)}
      </span>
    ),
  },
  { key: "created", compare: byNumber((job) => job.created_at), cell: (job) => <Time at={job.created_at} /> },
  {
    key: "started",
    hidden: true,
    compare: byNumber((job) => job.started_at),
    cell: (job) => <Time at={job.started_at} />,
  },
  { key: "ended", hidden: true, compare: byNumber((job) => job.ended_at), cell: (job) => <Time at={job.ended_at} /> },
  {
    key: "elapsed",
    compare: byNumber(elapsedSeconds),
    cell: (job) => <span className="tabular-nums">{elapsed(job) || "-"}</span>,
  },
  {
    key: "nodes",
    hidden: true,
    compare: byNumber((job) => job.node_count),
    cell: (job) => (
      <span title={job.nodes.join(", ")}>
        {pick(MESSAGES).nodeCount(job.node_count)}
        {job.nodes.length > 0 && <span className="text-muted-foreground"> · {pick(MESSAGES).namedNodes}</span>}
      </span>
    ),
  },
  { key: "uju", hidden: true, compare: byText((job) => job.uju_version), cell: (job) => job.uju_version || "-" },
  {
    key: "work_dir",
    hidden: true,
    compare: byText((job) => job.work_dir),
    cell: (job) => <Path path={job.work_dir} />,
  },
  { key: "out_dir", hidden: true, compare: byText((job) => job.out_dir), cell: (job) => <Path path={job.out_dir} /> },
  {
    key: "message",
    compare: byText((job) => job.message),
    // 남는 폭을 모두 쓰고, 넘치는 글은 줄임표로 줄입니다.
    className: "w-full max-w-0",
    cell: (job) => (
      <span className="block truncate text-muted-foreground" title={job.message}>
        {job.message}
      </span>
    ),
  },
];

export const DEFAULT_COLUMNS: string[] = JOB_COLUMNS.filter((column) => !column.hidden).map((column) => column.key);

/** 구간을 나누기 전에는 전체 수를 모르므로 `-` 입니다. */
function Progress({ job }: { job: Job }) {
  if (!job.runs_total) return <span className="text-muted-foreground">-</span>;
  return (
    <span className="flex items-center gap-2">
      <span className="h-1.5 w-14 shrink-0 overflow-hidden rounded-full bg-muted" aria-hidden>
        <span className={cn("block h-full", TONE_FILL[toneOf(job.state)])} style={{ width: `${job.percent}%` }} />
      </span>
      <span className="tabular-nums">
        {job.runs_done}/{job.runs_total} · {job.percent}%
      </span>
    </span>
  );
}

function Time({ at }: { at: number | null }) {
  return (
    <span className="tabular-nums" title={whenFull(at)}>
      {when(at)}
    </span>
  );
}

function Path({ path }: { path: string }) {
  return (
    <span className="block max-w-[22rem] truncate font-mono text-meta" title={path}>
      {path}
    </span>
  );
}
