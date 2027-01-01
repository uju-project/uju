import { useState } from "react";
import { cx, useMessages } from "@uju/board-ui";
import type { Job, Me } from "@/api/types";
import { ContextMenu, type Point } from "@/components/Menu";
import { Loadable, Muted } from "@/components/Page";
import { useJobs } from "@/hooks/queries";
import { useSelection } from "@/hooks/useSelection";
import { groupOf, type StateGroup } from "@/lib/jobs";
import { stateLabel } from "@/lib/messages";
import { closePanel, go, jobPath, type JobsPanel } from "@/lib/route";
import { useJobActions } from "./actions/useJobActions";
import { BulkBar } from "./BulkBar";
import { JOB_COLUMNS } from "./columns";
import { JobPanel } from "./detail/JobPanel";
import { EmptyJobs } from "./EmptyJobs";
import { GroupFilter } from "./GroupFilter";
import { JobMenuItems } from "./JobMenu";
import { JobsTable, type PickMode } from "./JobsTable";
import { JobsToolbar } from "./JobsToolbar";
import { SubmitPanel } from "./submit/SubmitPanel";
import { useFinishNotices } from "./useFinishNotices";
import { useJobKeys } from "./useJobKeys";
import { type JobsView, jobsView } from "./view";

const ko = {
  limit: (count: number) =>
    `최근 작업 ${count}개만 보입니다. 더 오래된 작업은 \`ujucluster show 번호\` 로 봅니다.`,
};
const en: typeof ko = {
  limit: (count) => `Only the latest ${count} jobs are shown. See older jobs with \`ujucluster show <number>\`.`,
};
const MESSAGES = { ko, en };

/** 조정자가 한 번에 주는 작업의 수입니다(`/api/jobs` 의 `limit` 기본값). */
const LIST_LIMIT = 200;

/** 작업 목록과, 그 오른쪽에서 작업 상세(`#/jobs/12`)나 제출 폼(`#/jobs/new`)을 여는 패널입니다. */
export function JobsPage({ me, panel }: { me: Me; panel: JobsPanel }) {
  const t = useMessages(MESSAGES);
  const view = jobsView.use();
  const jobs = useJobs(view.scope === "mine");
  const all = jobs.data ?? [];
  const [group, setGroup] = useState<StateGroup | null>(null);
  const [query, setQuery] = useState("");
  const found = search(all, query);
  const rows = sorted(group === null ? found : found.filter((job) => groupOf(job) === group), view.sort);
  const selection = useSelection(rows.map((job) => job.id));
  const selected = rows.filter((job) => selection.picked.has(job.id));
  const [menu, setMenu] = useState<{ at: Point; ids: number[] } | null>(null);
  const menuJobs = all.filter((job) => menu?.ids.includes(job.id));
  useFinishNotices(jobs.data, me);

  const showAll = () => {
    setGroup(null);
    setQuery("");
  };
  const actions = useJobActions(me, {
    // 요청이 거절된 작업은 사용자가 알아보도록 고른 채로 둡니다.
    onDone: (done) => selection.pick([...selection.picked].filter((id) => !done.some((job) => job.id === id))),
    onShow: (created) => {
      showAll();
      selection.pick(created.map((job) => job.id));
    },
  });

  const openId = panel.kind === "job" ? panel.id : null;
  const open = (job: Job) => go(jobPath(job.id));
  const index = rows.findIndex((job) => job.id === openId);
  const above = rows[index - 1];
  const below = index < 0 ? undefined : rows[index + 1];
  const onUp = above && (() => open(above));
  const onDown = below && (() => open(below));
  useJobKeys({
    onEscape: () => {
      // 제출 폼은 적던 값을 잃지 않게 Esc 로 닫지 않습니다.
      if (panel.kind === "job") closePanel();
      else if (panel.kind === "none") selection.clear();
    },
    onUp,
    onDown,
    onSelectAll: () => selection.pick(rows.map((job) => job.id)),
  });
  const pick = (job: Job, mode: PickMode, from?: Job) => {
    if (mode === "range") selection.pickTo(job.id, { from: from?.id });
    else if (mode === "toggle") selection.toggle(job.id);
    else {
      selection.anchorAt(job.id);
      open(job);
    }
  };

  const frame = {
    width: view.panelWidth,
    wide: view.panelWide,
    onWidth: (panelWidth: number) => jobsView.set({ panelWidth }),
    onWide: (panelWide: boolean) => jobsView.set({ panelWide }),
    onClose: closePanel,
  };
  return (
    <div className="relative flex h-full min-h-0">
      <div className="flex min-w-0 flex-1 flex-col">
        <JobsToolbar query={query} onQuery={setQuery} />
        <Loadable query={jobs}>
          {(loaded) => (
            <>
              <GroupFilter jobs={found} chosen={group} onChoose={setGroup} />
              {/* 목록은 흰 카드 하나입니다. 고른 작업의 동작 줄은 카드의 아래쪽에 겹쳐 그립니다. */}
              <div
                className={cx(
                  "relative mx-3 mb-3 min-h-0 flex-1 overflow-hidden md:mx-6 md:mb-6",
                  "rounded-xl bg-surface shadow-card",
                )}
              >
                <div
                  className={cx("h-full overflow-auto [container-type:inline-size]", selected.length > 0 && "pb-16")}
                >
                  {rows.length === 0 ? (
                    <EmptyJobs filtered={loaded.length > 0} mine={view.scope === "mine"} onShowAll={showAll} />
                  ) : (
                    <JobsTable
                      rows={rows}
                      columns={JOB_COLUMNS.filter((column) => column.locked || view.columns.includes(column.key))}
                      selection={selection}
                      openId={openId}
                      menuIds={menu?.ids ?? []}
                      onPick={pick}
                      onMenu={(job, at) =>
                        setMenu({ at, ids: selected.includes(job) ? selected.map(({ id }) => id) : [job.id] })
                      }
                    />
                  )}
                  {loaded.length >= LIST_LIMIT && (
                    <Muted className="px-4 py-3">{t.limit(LIST_LIMIT)}</Muted>
                  )}
                </div>
                {selected.length > 0 && (
                  <BulkBar jobs={selected} me={me} actions={actions} onClear={selection.clear} />
                )}
              </div>
            </>
          )}
        </Loadable>
      </div>
      {openId !== null && (
        <JobPanel id={openId} me={me} actions={actions} frame={frame} onUp={onUp} onDown={onDown} />
      )}
      {panel.kind === "new" && (
        <SubmitPanel key={panel.from ?? "new"} me={me} from={panel.from} recent={all} frame={frame} />
      )}
      {menu && menuJobs.length > 0 && (
        <ContextMenu at={menu.at} onClose={() => setMenu(null)}>
          <JobMenuItems jobs={menuJobs} me={me} actions={actions} onOpen={open} close={() => setMenu(null)} />
        </ContextMenu>
      )}
      {actions.dialog}
    </div>
  );
}

/** 번호, 이름, 소유자, 상태, 폴더, 메시지에 찾는 낱말이 모두 있는 작업입니다. */
function search(jobs: Job[], query: string): Job[] {
  const words = query.toLowerCase().split(/\s+/);
  return jobs.filter((job) => {
    const fields = [job.id, job.name, job.owner, stateLabel(job.state), job.work_dir, job.out_dir, job.message];
    const text = fields.join(" ").toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

function sorted(jobs: Job[], { key, desc }: JobsView["sort"]): Job[] {
  const column = JOB_COLUMNS.find((candidate) => candidate.key === key);
  if (!column) return jobs;
  const direction = desc ? -1 : 1;
  // 값이 같으면 최근 작업이 위입니다.
  return [...jobs].sort((a, b) => direction * column.compare(a, b) || b.id - a.id);
}
