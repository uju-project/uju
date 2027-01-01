import { ListChecks, Plus, ScrollText, Server } from "lucide-react";
import {
  AccountButton,
  Badge,
  cx,
  SidebarLink,
  SidebarNav,
  splitAccount,
  useMessages,
  useSidebarCollapsed,
} from "@uju/board-ui";
import type { Me, NodeStatus } from "@/api/types";
import { useCredentials, useJobs, useNodes } from "@/hooks/queries";
import { useOpenSettings } from "@/hooks/useSettings";
import { isEnded } from "@/lib/jobs";
import { COMMON, stateLabel } from "@/lib/messages";
import { AUDIT, go, JOBS, NEW_JOB, NODES, type Route } from "@/lib/route";

const ko = {
  screens: "화면",
  jobs: "작업",
  active: (count: number) => `진행 중인 내 작업 ${count}개`,
  nodes: "노드",
  audit: "감사 기록",
  counts: (total: number, busy: number, idle: number) => `노드 ${total}대 · 계산 중 ${busy} · 비어 있음 ${idle}`,
  trouble: (count: number) => `확인이 필요한 노드 ${count}대`,
};
const en: typeof ko = {
  screens: "Screens",
  jobs: "Jobs",
  active: (count) => `${count} active jobs of yours`,
  nodes: "Nodes",
  audit: "Audit log",
  counts: (total, busy, idle) => `${total} ${total === 1 ? "node" : "nodes"} · ${busy} busy · ${idle} idle`,
  trouble: (count) => `Nodes that need a look: ${count}`,
};
const MESSAGES = { ko, en };

/** 사이드바의 내용입니다. 위에서부터 새 작업, 화면 목록, 노드 현황입니다. */
export function Screens({ route, me }: { route: Route; me: Me }) {
  const t = useMessages(MESSAGES);
  const collapsed = useSidebarCollapsed();
  const { data: jobs = [] } = useJobs(true);
  const active = jobs.filter((job) => !isEnded(job.state)).length;
  return (
    <>
      <SidebarNav ariaLabel={t.screens}>
        <NewJobLink collapsed={collapsed} />
        <SidebarLink href={JOBS} icon={<ListChecks />} label={t.jobs} active={route.page === "jobs"}>
          {active > 0 && (
            <Badge tone="primary" title={t.active(active)}>
              {active}
            </Badge>
          )}
        </SidebarLink>
        <SidebarLink href={NODES} icon={<Server />} label={t.nodes} active={route.page === "nodes"} />
        {me.admin && <SidebarLink href={AUDIT} icon={<ScrollText />} label={t.audit} active={route.page === "audit"} />}
      </SidebarNav>
      <div className="min-h-4 flex-1" />
      {!collapsed && <NodeSummary />}
    </>
  );
}

/** 새 작업의 폼을 여는 링크입니다. 이 앱의 주요 동작이라 강조색으로 그립니다. */
function NewJobLink({ collapsed }: { collapsed: boolean }) {
  const t = useMessages(COMMON);
  return (
    <a
      href={NEW_JOB}
      title={collapsed ? t.newJob : undefined}
      aria-label={t.newJob}
      className={cx(
        "mb-2 flex h-8 shrink-0 items-center gap-2.5 rounded-md text-sm font-medium text-primary transition-colors",
        "hover:bg-primary/10",
        collapsed ? "w-8 justify-center" : "px-2",
      )}
      onClick={(event) => {
        // 열린 패널에서 옮길 때 브라우저 기록을 더하지 않도록 `go` 로 옮깁니다.
        event.preventDefault();
        go(NEW_JOB);
      }}
    >
      <span className="grid size-5 shrink-0 place-items-center rounded-full bg-primary text-on-primary">
        <Plus className="size-3.5" strokeWidth={2.5} />
      </span>
      {!collapsed && t.newJob}
    </a>
  );
}

const DOTS: Record<NodeStatus, string> = {
  busy: "bg-primary twinkle",
  available: "border-[1.5px] border-success",
  draining: "bg-warning",
  pending: "bg-warning",
  borrowing: "bg-warning",
  unreachable: "bg-danger",
  mismatch: "bg-danger",
  offline: "bg-ink-muted/30",
  hpcpack: "border-[1.5px] border-ink-muted/50",
  returning: "border-[1.5px] border-ink-muted/50",
};

/** 노드를 하나씩 점으로 그린 현황입니다. 누르면 노드 화면을 엽니다. */
function NodeSummary() {
  const t = useMessages(MESSAGES);
  const { data: nodes = [] } = useNodes();
  if (nodes.length === 0) return null;
  const count = (...statuses: NodeStatus[]) => nodes.filter((node) => statuses.includes(node.status)).length;
  const lent = count("hpcpack", "borrowing", "returning");
  const trouble = count("pending", "unreachable", "mismatch");
  return (
    <a href={NODES} className="mx-2.5 mb-2 block rounded-md px-2.5 py-2 transition-colors hover:bg-tray">
      <div className="flex flex-wrap gap-1.5" aria-hidden>
        {nodes.map(({ name, status }) => (
          <span
            key={name}
            title={`${name} · ${stateLabel(status)}`}
            className={cx("size-2.5 rounded-full", DOTS[status])}
          />
        ))}
      </div>
      <div className="mt-2 text-xs text-ink-muted">
        {t.counts(nodes.length, count("busy"), count("available"))}
        {lent > 0 && ` · HPC Pack ${lent}`}
      </div>
      {trouble > 0 && <div className="text-xs text-warning">{t.trouble(trouble)}</div>}
    </a>
  );
}

/** 사이드바 맨 아래의 계정입니다. 자격 증명을 등록해야 하면 점을 찍고, 누르면 자격 증명 설정을 엽니다. */
export function Account({ me }: { me: Me }) {
  const t = useMessages(COMMON);
  const collapsed = useSidebarCollapsed();
  const openSettings = useOpenSettings();
  const { data: credential } = useCredentials();
  const needsCredential = credential !== undefined && !(credential.registered && credential.valid);
  return (
    <AccountButton
      account={me.account}
      detail={[splitAccount(me.account).domain, me.admin && t.admin].filter(Boolean).join(" · ")}
      collapsed={collapsed}
      alert={needsCredential}
      onOpen={() => openSettings(needsCredential ? "credential" : "general")}
    />
  );
}
