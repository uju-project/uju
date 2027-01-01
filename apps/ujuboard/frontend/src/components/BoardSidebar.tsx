import type { ComponentType } from "react";
import { List, type LucideIcon, Play, Table2 } from "lucide-react";
import { AppSidebar, SidebarLink, SidebarNav } from "@uju/board-ui/AppSidebar";
import { useMessages } from "@uju/board-ui/i18n";
import { APP } from "@/lib/messages";
import { READONLY } from "@/lib/readonly";
import { type SideView, useLayoutStore } from "@/store/useLayoutStore";
import { AccountSettings } from "./AccountSettings";
import { RunPanel } from "./run/RunPanel";
import { TableListPanel } from "./table/TableListPanel";
import { VariablesPanel } from "./VariablesPanel";

const VIEWS: { view: SideView; hint: string; icon: LucideIcon; panel: ComponentType }[] = [
  { view: "variables", hint: "Alt+1", icon: List, panel: VariablesPanel },
  { view: "run", hint: "Alt+2", icon: Play, panel: RunPanel },
  { view: "tables", hint: "Alt+3", icon: Table2, panel: TableListPanel },
];
const SHOWN_VIEWS = READONLY ? VIEWS.filter(({ view }) => view === "variables") : VIEWS;

/** 화면 왼쪽의 사이드바입니다. 변수, 실행, 표 가운데 하나를 보입니다. 접으면 아이콘만 보입니다. */
export function BoardSidebar({ open }: { open: boolean }) {
  const t = useMessages(APP);
  const { sideView, sidebarWidth, openSide, setSideOpen } = useLayoutStore();
  const Panel = SHOWN_VIEWS.find(({ view }) => view === sideView)?.panel;

  return (
    <AppSidebar
      name="ujuboard"
      mark={<img src="favicon.svg" alt="" />}
      ariaLabel={t.leftSidebar}
      collapsed={!open}
      onCollapse={(collapsed) => setSideOpen(!collapsed)}
      width={sidebarWidth}
      footer={<AccountSettings collapsed={!open} />}
    >
      <SidebarNav ariaLabel={t.boardViews}>
        {SHOWN_VIEWS.map(({ view, hint, icon: Icon }) => (
          <SidebarLink
            key={view}
            icon={<Icon />}
            label={t[view]}
            hint={hint}
            active={open && view === sideView}
            onClick={() => openSide(view)}
          />
        ))}
      </SidebarNav>
      <div className={open ? "mt-2.5 min-h-0 flex-1 border-t border-border" : "flex-1"}>
        {open && Panel && <Panel />}
      </div>
    </AppSidebar>
  );
}
