import { useState } from "react";
import { Plus } from "lucide-react";
import { AppShell, IconButton, MAIN_ID, useMessages } from "@uju/board-ui";
import { needsDevUser } from "@/api/client";
import type { Me } from "@/api/types";
import { BrandMark } from "@/components/BrandMark";
import { SettingsDialog } from "@/components/SettingsDialog";
import { Account, Screens } from "@/components/Sidebar";
import { useMe } from "@/hooks/queries";
import { SettingsContext, type SettingsSection } from "@/hooks/useSettings";
import { COMMON } from "@/lib/messages";
import { go, JOBS, NEW_JOB, type Route, useRoute } from "@/lib/route";
import { AuditPage } from "@/pages/AuditPage";
import { DevLoginPage } from "@/pages/DevLoginPage";
import { JobsPage } from "@/pages/jobs/JobsPage";
import { NodesPage } from "@/pages/nodes/NodesPage";

const ko = {
  loginFailed: (reason: string) => `로그인을 확인하지 못했습니다: ${reason}`,
  sidebar: "사이드바",
};
const en: typeof ko = {
  loginFailed: (reason) => `Could not check the sign-in: ${reason}`,
  sidebar: "Sidebar",
};
const MESSAGES = { ko, en };

export default function App() {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const { data: me, error } = useMe();
  const route = useRoute();
  const [settings, setSettings] = useState<SettingsSection | null>(null);
  if (needsDevUser(error)) return <DevLoginPage />;
  if (!me) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 px-6 text-center">
        <BrandMark className="size-10" />
        <p className="max-w-md text-ink-muted">{error ? t.loginFailed(error.message) : common.loading}</p>
      </div>
    );
  }
  return (
    <SettingsContext.Provider value={setSettings}>
      <AppShell
        name="ujucluster"
        mark={<BrandMark />}
        href={JOBS}
        navLabel={t.sidebar}
        collapsedKey="ujucluster.sidebar"
        nav={<Screens route={route} me={me} />}
        footer={<Account me={me} />}
        barActions={
          <IconButton label={common.newJob} className="size-10 [&>svg]:size-5" onClick={() => go(NEW_JOB)}>
            <Plus />
          </IconButton>
        }
      >
        <main id={MAIN_ID} tabIndex={-1} className="relative min-h-0 min-w-0 flex-1 overflow-hidden outline-none">
          <Screen route={route} me={me} />
        </main>
      </AppShell>
      {settings && (
        <SettingsDialog me={me} section={settings} onSection={setSettings} onClose={() => setSettings(null)} />
      )}
    </SettingsContext.Provider>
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
