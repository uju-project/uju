import { Code2, GitBranch, Table2 } from "lucide-react";
import { cx, Segmented, useMessages } from "@uju/board-ui";
import { APP } from "@/lib/messages";
import { READONLY } from "@/lib/readonly";
import { type CenterView, useLayoutStore } from "@/store/useLayoutStore";
import { GraphPanel } from "./graph/GraphPanel";
import { PanelActions } from "./PanelActions";
import { CodePanel } from "./source/CodePanel";
import { TablePanel } from "./table/TablePanel";

const VIEWS: { view: CenterView; icon: typeof Code2; panel: typeof GraphPanel }[] = [
  { view: "graph", icon: GitBranch, panel: GraphPanel },
  { view: "code", icon: Code2, panel: CodePanel },
  { view: "table", icon: Table2, panel: TablePanel },
];
const SHOWN_VIEWS = READONLY ? VIEWS.filter(({ view }) => view !== "table") : VIEWS;

/**
 * 가운데 패널입니다. 그래프, 코드, 표 가운데 하나를 보입니다.
 *
 * 그래프는 바탕 위에 그리고, 코드와 표는 흰 면 위에 그립니다. 머리도 그 면을 따릅니다.
 */
export function CenterPanel() {
  const t = useMessages(APP);
  const { centerView, showCenter } = useLayoutStore();
  const Panel = VIEWS.find(({ view }) => view === centerView)!.panel;
  return (
    <section className={cx("flex h-full min-h-0 flex-col", centerView === "graph" ? "bg-page" : "bg-surface")}>
      <div className="panel-header justify-between pl-3 pr-2">
        <Segmented
          ariaLabel={t.centerViews}
          value={centerView}
          options={SHOWN_VIEWS.map(({ view, icon: Icon }) => ({ value: view, label: t[view], icon: <Icon /> }))}
          onChange={showCenter}
        />
        <div className="flex">
          <PanelActions panel="center" />
        </div>
      </div>
      <div className="min-h-0 flex-1">
        <Panel />
      </div>
    </section>
  );
}
