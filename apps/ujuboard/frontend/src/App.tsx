import { type MouseEvent, useEffect, useRef } from "react";
import { startResize } from "@uju/board-ui/resize";
import { BoardSidebar } from "@/components/BoardSidebar";
import { CenterPanel } from "@/components/CenterPanel";
import { DataPanel } from "@/components/data/DataPanel";
import { DependencyPanel } from "@/components/DependencyPanel";
import { StatusBar } from "@/components/StatusBar";
import { TopBar } from "@/components/TopBar";
import { TooltipProvider } from "@/components/ui/tooltip";
import { useModel, useVariables } from "@/hooks/queries";
import { useShortcuts } from "@/hooks/useShortcuts";
import { useViewFileDrop } from "@/hooks/useViewFileDrop";
import { isNarrow, useNarrow } from "@/lib/narrow";
import { READONLY } from "@/lib/readonly";
import { useBoardStore, useVariable } from "@/store/useBoardStore";
import { isShown, useLayoutStore } from "@/store/useLayoutStore";

export default function App() {
  useStartingScreen();
  useKnownSelection();
  useUnsavedTableWarning();
  useShortcuts();
  useViewFileDrop();

  const layout = useLayoutStore();
  // 넓은 화면에서 우측 패널이 본문을 채우는 동안에는 사이드바를 접어 보입니다. 좁은 화면에서는 사이드바가 본문을
  // 덮습니다.
  const narrow = useNarrow();
  const sideOpen = layout.open.side && (narrow || layout.maximized !== "right");

  return (
    <TooltipProvider delayDuration={300}>
      <div className="relative flex h-screen overflow-hidden">
        <BoardSidebar open={sideOpen} />
        {sideOpen && <SidebarResizer />}
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar sideOpen={sideOpen} />
          <Panels />
          <StatusBar />
        </div>
      </div>
    </TooltipProvider>
  );
}

// =============================================================================
// 본문의 패널
// =============================================================================
/** 가운데 패널과, 그 아래의 의존 관계 패널과, 오른쪽의 값 패널입니다. */
function Panels() {
  const layout = useLayoutStore();
  const rowRef = useRef<HTMLDivElement>(null);
  const { maximized, centerPercent, bottomHeight } = layout;
  const showBottom = isShown(layout, "bottom");
  const showRight = isShown(layout, "right");
  const fills = "min-h-0 flex-1";

  const resizeCenter = (event: MouseEvent) => {
    const scale = 100 / rowRef.current!.clientWidth;
    startResize(event, { axis: "x", from: centerPercent, min: 20, max: 85, scale }, (percent) =>
      layout.resize({ centerPercent: percent }),
    );
  };
  const resizeBottom = (event: MouseEvent) =>
    startResize(event, { axis: "y", from: bottomHeight, min: 120, max: 600, scale: -1 }, (height) =>
      layout.resize({ bottomHeight: height }),
    );

  return (
    <div ref={rowRef} className="flex min-h-0 flex-1">
      {maximized !== "right" && (
        <div className="flex min-w-0 flex-col" style={{ flex: showRight ? `${centerPercent} 1 0` : "1 1 0" }}>
          {maximized !== "bottom" && (
            <div className={fills}>
              <CenterPanel />
            </div>
          )}
          {showBottom && maximized !== "bottom" && <div onMouseDown={resizeBottom} className="ide-resizer-y" />}
          {showBottom && (
            <div
              className={maximized === "bottom" ? fills : "shrink-0"}
              style={maximized === "bottom" ? undefined : { height: bottomHeight }}
            >
              <DependencyPanel />
            </div>
          )}
        </div>
      )}
      {showRight && maximized !== "right" && <div onMouseDown={resizeCenter} className="ide-resizer-x" />}
      {showRight && (
        <div className="min-w-0" style={{ flex: maximized === "right" ? "1 1 0" : `${100 - centerPercent} 1 0` }}>
          <DataPanel />
        </div>
      )}
    </div>
  );
}

function SidebarResizer() {
  const width = useLayoutStore((state) => state.sidebarWidth);
  const resize = useLayoutStore((state) => state.resize);
  const onMouseDown = (event: MouseEvent) =>
    startResize(event, { axis: "x", from: width, min: 240, max: 600 }, (next) => resize({ sidebarWidth: next }));
  return <div onMouseDown={onMouseDown} className="ide-resizer-x -ml-px max-md:hidden" />;
}

// =============================================================================
// 화면 전체의 동작
// =============================================================================
/** 처음 한 번, 보기 파일이 고른 변수를 엽니다. 아직 계산하지 않았으면 입력을 확인하도록 실행 탭을 엽니다. */
function useStartingScreen() {
  const { data: model } = useModel();
  const started = useRef(false);
  useEffect(() => {
    if (!model || started.current) return;
    started.current = true;
    if (model.initial_variable) useBoardStore.getState().selectVariable(model.initial_variable);
    if (!READONLY && !model.computed && !isNarrow()) useLayoutStore.getState().openSide("run");
  }, [model]);
}

/** 그래프에 없는 변수를 선택 기록에서 뺍니다. 다른 모델을 열었거나 코드에서 정의를 지운 경우입니다. */
function useKnownSelection() {
  const { data: variables, isPlaceholderData } = useVariables();
  useEffect(() => {
    if (!variables || isPlaceholderData) return;
    useBoardStore.getState().keepVariables(new Set(variables.map((variable) => variable.name)));
  }, [variables, isPlaceholderData]);

  // 좁은 화면에서는 변수를 고르면 본문을 덮은 사이드바를 닫습니다.
  const variable = useVariable();
  useEffect(() => {
    if (variable && isNarrow()) useLayoutStore.getState().setSideOpen(false);
  }, [variable]);
}

/** 저장하지 않은 표가 있으면 창을 닫을 때 브라우저가 묻습니다. 보드 서버를 끄면 그 수정이 없어집니다. */
function useUnsavedTableWarning() {
  const { data: model } = useModel();
  const unsaved = !READONLY && !!model?.unsaved_tables.length;
  useEffect(() => {
    if (!unsaved) return;
    const ask = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", ask);
    return () => window.removeEventListener("beforeunload", ask);
  }, [unsaved]);
}
