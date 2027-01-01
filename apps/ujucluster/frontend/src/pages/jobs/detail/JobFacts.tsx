import type { ReactNode } from "react";
import { useMessages } from "@uju/board-ui/i18n";
import type { JobDetail, Me } from "@/api/types";
import { CopyButton } from "@/components/CopyButton";
import { when } from "@/lib/format";
import { canCancel, priorityLabel } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import type { JobActions } from "../actions/useJobActions";
import { PrioritySelect } from "../PrioritySelect";

const ko = {
  facts: "작업 정보",
  name: "이름",
  build: "빌드",
  buildHint: "plan 이 이 작업에 정한 빌드입니다. 실행 태스크는 이 폴더를 --build-dir 로 씁니다",
  buildDir: "빌드 폴더",
  owner: "소유자",
  nodes: "노드",
  atOnce: (count: number) => `동시에 ${count}대`,
  among: (names: string) => `${names} 가운데`,
  anyNode: "승인된 아무 노드",
  split: "나누기",
  pieces: (count: number) => `구간 ${count}개`,
  workers: (count: number | null) => `노드 안 워커 ${count ? `${count}개` : "자동"}`,
  merge: "끝나면 합침",
  noMerge: "합치지 않음",
  version: "uju 버전",
  versionLater: "구간을 나눈 노드의 버전으로 정해집니다",
  times: "시각",
  timesText: (created: string, started: string, ended: string) => `제출 ${created} · 시작 ${started} · 종료 ${ended}`,
  notify: "알림",
  notifyText: "끝나면 메일을 보냅니다",
};
const en: typeof ko = {
  facts: "Job details",
  name: "Name",
  build: "Build",
  buildHint: "The build that plan chose for this job. Run tasks use this folder as --build-dir",
  buildDir: "build folder",
  owner: "Owner",
  nodes: "Nodes",
  atOnce: (count) => `${count} at once`,
  among: (names) => `among ${names}`,
  anyNode: "any approved node",
  split: "Split",
  pieces: (count) => `${count} pieces`,
  workers: (count) => (count ? `${count} workers per node` : "automatic workers per node"),
  merge: "merge at the end",
  noMerge: "no merge",
  version: "uju version",
  versionLater: "Set by the node that splits the pieces",
  times: "Times",
  timesText: (created, started, ended) => `Submitted ${created} · Started ${started} · Ended ${ended}`,
  notify: "Notice",
  notifyText: "Sends a mail at the end",
};
const MESSAGES = { ko, en };

/** 작업을 제출할 때 정한 값입니다. 우선순위는 여기서 바꿀 수 있습니다. */
export function JobFacts({ job, me, actions }: { job: JobDetail; me: Me; actions: JobActions }) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const split = [t.pieces(job.pieces), t.workers(job.jobs), job.merge ? t.merge : t.noMerge];
  return (
    <section aria-label={t.facts}>
      <dl className="grid grid-cols-[6.5rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-ui">
        <Fact label={t.name}>{job.name}</Fact>
        <Fact label={common.outDir}>
          <Path path={job.out_dir} label={common.outDir} />
        </Fact>
        <Fact label={common.workDir}>
          <Path path={job.work_dir} label={common.workDir} />
        </Fact>
        {job.build_dir && (
          <Fact label={t.build} title={t.buildHint}>
            <Path path={job.build_dir} label={t.buildDir} />
          </Fact>
        )}
        <Fact label={t.owner}>{job.owner}</Fact>
        <Fact label={common.priority}>
          {canCancel(job, me) ? (
            <PrioritySelect
              aria-label={common.priority}
              className="h-8 w-40"
              value={job.priority}
              disabled={actions.busy}
              onChange={(priority) => actions.setPriority([job], priority)}
            />
          ) : (
            priorityLabel(job.priority)
          )}
        </Fact>
        <Fact label={t.nodes}>
          {t.atOnce(job.node_count)}
          <Quiet> · {job.nodes.length > 0 ? t.among(job.nodes.join(", ")) : t.anyNode}</Quiet>
        </Fact>
        <Fact label={t.split}>{split.join(" · ")}</Fact>
        <Fact label={t.version}>{job.uju_version || <Quiet>{t.versionLater}</Quiet>}</Fact>
        <Fact label={t.times}>
          <span className="tabular-nums">
            {t.timesText(when(job.created_at), when(job.started_at), when(job.ended_at))}
          </span>
        </Fact>
        {job.notify && <Fact label={t.notify}>{t.notifyText}</Fact>}
      </dl>
    </section>
  );
}

function Fact({ label, title, children }: { label: string; title?: string; children: ReactNode }) {
  return (
    <>
      <dt className="pt-0.5 text-meta text-muted-foreground" title={title}>
        {label}
      </dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <span className="text-muted-foreground">{children}</span>;
}

function Path({ path, label }: { path: string; label: string }) {
  return (
    <span className="flex min-w-0 items-start gap-1">
      <span className="min-w-0 break-all pt-px font-mono text-meta">{path}</span>
      <CopyButton text={path} label={label} />
    </span>
  );
}
