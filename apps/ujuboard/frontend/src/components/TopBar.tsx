import { PanelBottom, PanelLeft, PanelRight } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { APP } from "@/lib/messages";
import { type Dock, isShown, useLayoutStore } from "@/store/useLayoutStore";
import { HistoryButtons } from "./HistoryButtons";
import { IconButton } from "./ui/icon-button";
import { VariableSearch } from "./VariableSearch";

/**
 * 본문 위의 막대입니다. 가운데에 변수 검색을, 오른쪽에 패널을 여닫는 버튼을 둡니다.
 *
 * 좁은 화면에서는 검색창이 줄고 버튼은 폭을 지킵니다. 버튼이 가려지면 본문을 덮은 패널을 닫을 수 없습니다.
 */
export function TopBar({ sideOpen }: { sideOpen: boolean }) {
  const t = useMessages(APP);
  const layout = useLayoutStore();
  return (
    <header
      className={cn(
        "grid h-12 shrink-0 grid-cols-[1fr_auto] items-center gap-2 border-b border-border bg-background px-3",
        "sm:grid-cols-[1fr_minmax(0,34rem)_1fr] sm:gap-3",
      )}
    >
      <div className="flex min-w-0 items-center gap-1 sm:col-start-2">
        <nav className="flex" aria-label={t.history}>
          <HistoryButtons size="lg" />
        </nav>
        <VariableSearch />
      </div>
      <div className="flex justify-end">
        <PanelToggle panel="side" open={sideOpen} onClick={() => layout.setSideOpen(!sideOpen)} />
        <PanelToggle panel="bottom" open={isShown(layout, "bottom")} onClick={() => layout.toggleDock("bottom")} />
        <PanelToggle panel="right" open={isShown(layout, "right")} onClick={() => layout.toggleDock("right")} />
      </div>
    </header>
  );
}

const PANELS = {
  side: { icon: PanelLeft, area: { x: 3, y: 3, width: 6, height: 18 } },
  bottom: { icon: PanelBottom, area: { x: 3, y: 15, width: 18, height: 6 } },
  right: { icon: PanelRight, area: { x: 15, y: 3, width: 6, height: 18 } },
};

/** 패널을 여닫는 버튼입니다. 연 패널은 아이콘에서 그 영역을 칠합니다. */
function PanelToggle({ panel, open, onClick }: { panel: "side" | Dock; open: boolean; onClick: () => void }) {
  const t = useMessages(APP);
  const { icon: Icon, area } = PANELS[panel];
  return (
    <IconButton size="lg" label={t.togglePanel[panel]} aria-expanded={open} onClick={onClick}>
      <Icon>{open && <rect {...area} fill="currentColor" stroke="none" />}</Icon>
    </IconButton>
  );
}
