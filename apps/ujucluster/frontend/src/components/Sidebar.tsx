import { ListChecks, Plus, ScrollText, Server } from "lucide-react";
import { AccountButton, splitAccount } from "@uju/board-ui/AccountButton";
import { AppSidebar, SidebarLink, SidebarNav } from "@uju/board-ui/AppSidebar";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Me, NodeStatus } from "@/api/types";
import { BrandMark } from "@/components/BrandMark";
import { useCredentials, useJobs, useNodes } from "@/hooks/queries";
import { useOpenSettings } from "@/hooks/useSettings";
import { isEnded } from "@/lib/jobs";
import { COMMON, stateLabel } from "@/lib/messages";
import { AUDIT, go, JOBS, NEW_JOB, NODES, type Route } from "@/lib/route";

const ko = {
  sidebar: "사이드바",
  screens: "화면",
  jobs: "작업",
  active: (count: number) => `진행 중인 내 작업 ${count}개`,
  nodes: "노드",
  audit: "감사 기록",
  counts: (total: number, busy: number, idle: number) => `노드 ${total}대 · 계산 중 ${busy} · 비어 있음 ${idle}`,
  trouble: (count: number) => `확인이 필요한 노드 ${count}대`,
};
const en: typeof ko = {
  sidebar: "Sidebar",
  screens: "Screens",
  jobs: "Jobs",
  active: (count) => `${count} active jobs of yours`,
  nodes: "Nodes",
  audit: "Audit log",
  counts: (total, busy, idle) => `${total} ${total === 1 ? "node" : "nodes"} · ${busy} busy · ${idle} idle`,
  trouble: (count) => `Nodes that need a look: ${count}`,
};
const MESSAGES = { ko, en };

interface SidebarProps {
  route: Route;
  me: Me;
  collapsed: boolean;
  /** 접기 버튼이 부르는 함수입니다. 없으면 버튼을 그리지 않습니다. */
  onCollapse?: (collapsed: boolean) => void;
  /** 화면을 옮기거나 창을 열 때 부릅니다. 좁은 화면에서 사이드바를 닫는 데 씁니다. */
  onNavigate?: () => void;
}

export function Sidebar({ route, me, collapsed, onCollapse, onNavigate }: SidebarProps) {
  const t = useMessages(MESSAGES);
  const { data: jobs = [] } = useJobs(true);
  const active = jobs.filter((job) => !isEnded(job.state)).length;
  return (
    <AppSidebar
      name="ujucluster"
      mark={<BrandMark />}
      href={JOBS}
      onBrandClick={onNavigate}
      ariaLabel={t.sidebar}
      collapsed={collapsed}
      onCollapse={onCollapse}
      footer={<Account me={me} collapsed={collapsed} onNavigate={onNavigate} />}
    >
      <SidebarNav ariaLabel={t.screens}>
        <NewJobButton collapsed={collapsed} onNavigate={onNavigate} />
        <SidebarLink
          href={JOBS}
          icon={<ListChecks />}
          label={t.jobs}
          active={route.page === "jobs"}
          onClick={onNavigate}
        >
          {active > 0 && (
            <span
              className="rounded-full bg-primary/10 px-1.5 text-shell-sm font-medium tabular-nums text-primary"
              title={t.active(active)}
            >
              {active}
            </span>
          )}
        </SidebarLink>
        <SidebarLink
          href={NODES}
          icon={<Server />}
          label={t.nodes}
          active={route.page === "nodes"}
          onClick={onNavigate}
        />
        {me.admin && (
          <SidebarLink
            href={AUDIT}
            icon={<ScrollText />}
            label={t.audit}
            active={route.page === "audit"}
            onClick={onNavigate}
          />
        )}
      </SidebarNav>
      <div className="min-h-4 flex-1" />
      {!collapsed && <NodeSummary onNavigate={onNavigate} />}
    </AppSidebar>
  );
}

function NewJobButton({ collapsed, onNavigate }: Pick<SidebarProps, "collapsed" | "onNavigate">) {
  const t = useMessages(COMMON);
  return (
    <button
      type="button"
      title={collapsed ? t.newJob : undefined}
      aria-label={t.newJob}
      className={cn(
        "mb-2 flex h-9 items-center gap-2.5 rounded-lg text-shell font-medium text-primary transition-colors",
        "hover:bg-primary/10",
        collapsed ? "w-9 justify-center" : "px-2",
      )}
      onClick={() => {
        go(NEW_JOB);
        onNavigate?.();
      }}
    >
      <span
        className={cn(
          "flex h-6 w-6 shrink-0 items-center justify-center rounded-full",
          "bg-primary text-primary-foreground",
        )}
      >
        <Plus className="h-4 w-4" strokeWidth={2.5} />
      </span>
      {!collapsed && t.newJob}
    </button>
  );
}

const DOTS: Record<NodeStatus, string> = {
  busy: "bg-primary twinkle",
  available: "border-[1.5px] border-success",
  draining: "bg-warning",
  pending: "bg-warning",
  borrowing: "bg-warning",
  unreachable: "bg-destructive",
  mismatch: "bg-destructive",
  offline: "bg-muted-foreground/30",
  hpcpack: "border-[1.5px] border-muted-foreground/50",
  returning: "border-[1.5px] border-muted-foreground/50",
};

/** 노드를 하나씩 점으로 그린 현황입니다. 누르면 노드 화면을 엽니다. */
function NodeSummary({ onNavigate }: Pick<SidebarProps, "onNavigate">) {
  const t = useMessages(MESSAGES);
  const { data: nodes = [] } = useNodes();
  if (nodes.length === 0) return null;
  const count = (...statuses: NodeStatus[]) => nodes.filter((node) => statuses.includes(node.status)).length;
  const lent = count("hpcpack", "borrowing", "returning");
  const trouble = count("pending", "unreachable", "mismatch");
  return (
    <a
      href={NODES}
      className="mx-2.5 mb-2 block rounded-lg px-2.5 py-2 transition-colors hover:bg-accent/60"
      onClick={onNavigate}
    >
      <div className="flex flex-wrap gap-1.5" aria-hidden>
        {nodes.map(({ name, status }) => (
          <span
            key={name}
            title={`${name} · ${stateLabel(status)}`}
            className={cn("h-2.5 w-2.5 rounded-full", DOTS[status])}
          />
        ))}
      </div>
      <div className="mt-2 text-meta text-muted-foreground">
        {t.counts(nodes.length, count("busy"), count("available"))}
        {lent > 0 && ` · HPC Pack ${lent}`}
      </div>
      {trouble > 0 && <div className="text-meta text-warning">{t.trouble(trouble)}</div>}
    </a>
  );
}

/** 사이드바 맨 아래의 계정입니다. 자격 증명을 등록해야 하면 점을 찍고, 누르면 자격 증명 설정을 엽니다. */
function Account({ me, collapsed, onNavigate }: Pick<SidebarProps, "me" | "collapsed" | "onNavigate">) {
  const t = useMessages(COMMON);
  const openSettings = useOpenSettings();
  const { data: credential } = useCredentials();
  const needsCredential = credential !== undefined && !(credential.registered && credential.valid);
  return (
    <AccountButton
      account={me.account}
      detail={[splitAccount(me.account).domain, me.admin && t.admin].filter(Boolean).join(" · ")}
      collapsed={collapsed}
      alert={needsCredential}
      onOpen={() => {
        onNavigate?.();
        openSettings(needsCredential ? "credential" : "general");
      }}
    />
  );
}
