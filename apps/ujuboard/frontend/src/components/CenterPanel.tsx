import * as Tabs from "@radix-ui/react-tabs";
import { Code2, GitBranch, Table2 } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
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

/** 가운데 패널입니다. 그래프, 코드, 표 가운데 하나를 보입니다. */
export function CenterPanel() {
  const t = useMessages(APP);
  const { centerView, showCenter } = useLayoutStore();
  return (
    <Tabs.Root
      value={centerView}
      onValueChange={(view) => showCenter(view as CenterView)}
      className="flex h-full min-h-0 flex-col"
    >
      <div className="ide-panel-header justify-between border-b border-border bg-card pl-1 pr-2">
        <Tabs.List className="flex h-full">
          {SHOWN_VIEWS.map(({ view, icon: Icon }) => (
            <Tabs.Trigger
              key={view}
              value={view}
              className={cn(
                "flex items-center gap-1.5 border-b-2 border-transparent px-3 text-[12px] font-medium",
                "text-muted-foreground transition-colors focus-inset hover:bg-accent/70 hover:text-foreground",
                "data-[state=active]:border-primary data-[state=active]:text-foreground",
              )}
            >
              <Icon className="size-4" />
              {t[view]}
            </Tabs.Trigger>
          ))}
        </Tabs.List>
        <PanelActions panel="center" />
      </div>
      {SHOWN_VIEWS.map(({ view, panel: Panel }) => (
        <Tabs.Content key={view} value={view} className="min-h-0 flex-1 bg-background focus-visible:outline-none">
          <Panel />
        </Tabs.Content>
      ))}
    </Tabs.Root>
  );
}
