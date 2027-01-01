import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { Menu, Plus } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { useThemeMode } from "@uju/board-ui/theme";
import { needsDevUser } from "@/api/client";
import type { Me } from "@/api/types";
import { BrandMark } from "@/components/BrandMark";
import { SettingsDialog } from "@/components/SettingsDialog";
import { Sidebar } from "@/components/Sidebar";
import { IconButton } from "@/components/ui/button";
import { useMe } from "@/hooks/queries";
import { SettingsContext, type SettingsSection } from "@/hooks/useSettings";
import { COMMON } from "@/lib/messages";
import { prefs } from "@/lib/prefs";
import { go, JOBS, NEW_JOB, type Route, useRoute } from "@/lib/route";
import { AuditPage } from "@/pages/AuditPage";
import { DevLoginPage } from "@/pages/DevLoginPage";
import { JobsPage } from "@/pages/jobs/JobsPage";
import { NodesPage } from "@/pages/nodes/NodesPage";

const ko = {
  loginFailed: (reason: string) => `로그인을 확인하지 못했습니다: ${reason}`,
  openMenu: "메뉴 열기",
  menu: "메뉴",
};
const en: typeof ko = {
  loginFailed: (reason) => `Could not check the sign-in: ${reason}`,
  openMenu: "Open menu",
  menu: "Menu",
};
const MESSAGES = { ko, en };

/** index.html 도 이 키로 테마를 읽습니다. */
const THEME_KEY = "ujucluster.theme";

export default function App() {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const { data: me, error } = useMe();
  const [theme, setTheme] = useThemeMode(THEME_KEY);
  const [settings, setSettings] = useState<SettingsSection | null>(null);
  if (needsDevUser(error)) return <DevLoginPage />;
  if (!me) {
    return (
      <div className="flex h-[100dvh] flex-col items-center justify-center gap-4 px-6 text-center">
        <BrandMark className="h-10 w-10" />
        <p className="max-w-md text-ui text-muted-foreground">
          {error ? t.loginFailed(error.message) : common.loading}
        </p>
      </div>
    );
  }
  return (
    <SettingsContext.Provider value={setSettings}>
      <Layout me={me} />
      {settings && (
        <SettingsDialog
          me={me}
          section={settings}
          onSection={setSettings}
          onClose={() => setSettings(null)}
          theme={theme}
          onTheme={setTheme}
        />
      )}
    </SettingsContext.Provider>
  );
}

/** 왼쪽에 사이드바, 오른쪽에 화면 하나를 둡니다. 좁은 화면에서는 위쪽 막대의 메뉴 버튼으로 사이드바를 엽니다. */
function Layout({ me }: { me: Me }) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const route = useRoute();
  const { sidebarCollapsed } = prefs.use();
  const [drawer, setDrawer] = useState(false);
  const closeDrawer = useCallback(() => setDrawer(false), []);
  return (
    <div className="flex h-[100dvh]">
      <div className="hidden md:flex">
        <Sidebar
          route={route}
          me={me}
          collapsed={sidebarCollapsed}
          onCollapse={(collapsed) => prefs.set({ sidebarCollapsed: collapsed })}
        />
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-1 border-b border-border bg-sidebar px-1.5 md:hidden">
          <IconButton label={t.openMenu} className="h-10 w-10 [&>svg]:h-5 [&>svg]:w-5" onClick={() => setDrawer(true)}>
            <Menu />
          </IconButton>
          <a href={JOBS} className="flex min-w-0 flex-1 items-center gap-2 px-1">
            <BrandMark className="h-5 w-5 shrink-0" />
            <span className="truncate text-[15px] font-semibold tracking-tight">ujucluster</span>
          </a>
          <IconButton label={common.newJob} className="h-10 w-10 [&>svg]:h-5 [&>svg]:w-5" onClick={() => go(NEW_JOB)}>
            <Plus />
          </IconButton>
        </header>
        <main className="relative min-h-0 flex-1 overflow-hidden">
          <Screen route={route} me={me} />
        </main>
      </div>
      {drawer && (
        <Drawer label={t.menu} onClose={closeDrawer}>
          <Sidebar route={route} me={me} collapsed={false} onNavigate={closeDrawer} />
        </Drawer>
      )}
    </div>
  );
}

function Screen({ route, me }: { route: Route; me: Me }) {
  switch (route.page) {
    case "jobs":
      return <JobsPage me={me} panel={route.panel} />;
    case "nodes":
      return <NodesPage me={me} />;
    case "audit":
      return <AuditPage />;
  }
}

/** 사이드바를 화면 옆에 두는 너비입니다(Tailwind 의 `md`). */
const WIDE_SCREEN = "(min-width: 768px)";

/** 좁은 화면에서 왼쪽에 여는 사이드바입니다. Esc 를 누르거나 바깥을 누를 때, 화면이 넓어질 때 닫습니다. */
function Drawer({ label, onClose, children }: { label: string; onClose: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
    const wide = window.matchMedia(WIDE_SCREEN);
    wide.addEventListener("change", onClose);
    return () => wide.removeEventListener("change", onClose);
  }, [onClose]);
  return (
    <dialog
      ref={dialog}
      aria-label={label}
      onClose={onClose}
      onClick={(event) => {
        if (event.target === dialog.current) onClose();
      }}
      className={cn(
        "inset-y-0 left-0 m-0 h-[100dvh] max-h-none w-fit max-w-none overflow-visible bg-transparent p-0",
        "shadow-float backdrop:bg-black/45",
      )}
    >
      {children}
    </dialog>
  );
}
