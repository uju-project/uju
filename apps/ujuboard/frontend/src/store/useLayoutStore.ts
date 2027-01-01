// 패널의 배치입니다. 넓은 화면과 좁은 화면의 배치를 따로 브라우저에 기억합니다.

import { create } from "zustand";
import { persist } from "zustand/middleware";
import { isNarrow } from "@uju/board-ui";
import { READONLY } from "@/lib/readonly";
import { useBoardStore } from "./useBoardStore";

export type SideView = "variables" | "run" | "tables";
export type CenterView = "graph" | "code" | "table";
/** 가운데 패널의 아래와 오른쪽에 두는 패널입니다. */
export type Dock = "bottom" | "right";

interface Layout {
  sideView: SideView;
  centerView: CenterView;
  /** 연 패널입니다. `side` 는 사이드바입니다. */
  open: Record<"side" | Dock, boolean>;
  /** 넓힌 패널입니다. `center` 는 다른 두 패널을 숨기고, `right` 는 본문을 채우고, `bottom` 은 가운데를 채웁니다. */
  maximized: "center" | Dock | null;
  sidebarWidth: number;
  bottomHeight: number;
  /** 우측 패널을 뺀 영역의 폭(%)입니다. */
  centerPercent: number;
  /** 코드의 긴 줄을 탭 폭에서 접습니다. */
  codeWrap: boolean;
}

interface LayoutState extends Layout {
  /** 1 씩 늘어날 때마다 사이드바의 목록이 포커스를 받습니다. */
  listFocus: number;
  openSide: (view: SideView) => void;
  setSideOpen: (open: boolean) => void;
  showCenter: (view: CenterView) => void;
  /** 표를 표 탭에 엽니다. */
  openTable: (name: string) => void;
  toggleDock: (dock: Dock) => void;
  closeDock: (dock: Dock) => void;
  toggleMaximized: (panel: "center" | Dock) => void;
  toggleCodeWrap: () => void;
  resize: (size: Partial<Pick<Layout, "sidebarWidth" | "bottomHeight" | "centerPercent">>) => void;
}

const INITIAL: Layout = {
  sideView: "variables",
  centerView: "graph",
  open: { side: true, bottom: true, right: true },
  maximized: null,
  sidebarWidth: 300,
  bottomHeight: 220,
  centerPercent: 60,
  codeWrap: false,
};

/** 가운데만 보이는 배치입니다. 좁은 화면에서는 사이드바와 패널이 본문을 덮으므로 한 번에 하나만 엽니다. */
const CENTER_ONLY = { open: { side: false, bottom: false, right: false }, maximized: null };

export const useLayoutStore = create<LayoutState>()(
  persist(
    (set) => ({
      ...INITIAL,
      listFocus: 0,

      openSide: (view) =>
        set((state) => ({
          ...withSide(state, true),
          sideView: view,
          listFocus: view === "run" ? state.listFocus : state.listFocus + 1,
        })),
      setSideOpen: (open) => set((state) => withSide(state, open)),

      showCenter: (view) => set({ centerView: view }),
      openTable: (name) => {
        useBoardStore.setState({ table: name });
        set((state) => ({
          ...(isNarrow() ? CENTER_ONLY : { maximized: state.maximized === "center" ? "center" : null }),
          centerView: "table",
        }));
      },

      toggleDock: (dock) =>
        set((state) => {
          if (isShown(state, dock)) return withoutDock(state, dock);
          if (isNarrow()) return { open: { ...CENTER_ONLY.open, [dock]: true }, maximized: dock };
          return {
            open: { ...state.open, [dock]: true },
            maximized: state.maximized === "center" ? null : state.maximized,
          };
        }),
      closeDock: (dock) => set((state) => withoutDock(state, dock)),
      toggleMaximized: (panel) => set((state) => ({ maximized: state.maximized === panel ? null : panel })),

      toggleCodeWrap: () => set((state) => ({ codeWrap: !state.codeWrap })),
      resize: (size) => set(size),
    }),
    {
      name: isNarrow() ? "ujuboard.layout.narrow" : "ujuboard.layout",
      partialize: ({ listFocus: _, ...layout }) => layout,
      merge: (saved, initial) => ({ ...initial, ...startingLayout({ ...INITIAL, ...(saved as Partial<Layout>) }) }),
    },
  ),
);

/** 열었고, 가운데를 넓혀 숨기지도 않은 패널인지입니다. */
export function isShown(layout: Layout, dock: Dock): boolean {
  return layout.open[dock] && layout.maximized !== "center";
}

/** 기억한 배치로 만든 시작 배치입니다. 가운데는 넓히지 않은 채로, 좁은 화면에서는 패널을 닫은 채로 시작합니다. */
function startingLayout(saved: Layout): Layout {
  const layout = saved.maximized === "center" ? { ...saved, maximized: null } : saved;
  const shown = isNarrow() ? { ...layout, ...CENTER_ONLY } : layout;
  // 읽기 전용 화면에는 실행 탭과 표가 없습니다.
  if (!READONLY) return shown;
  return { ...shown, sideView: "variables", centerView: shown.centerView === "code" ? "code" : "graph" };
}

/** 사이드바를 열거나 닫은 배치입니다. 넓은 화면에서는 본문을 채운 우측 패널과 사이드바를 함께 두지 않습니다. */
function withSide(layout: Layout, open: boolean): Partial<Layout> {
  const covered = open && layout.maximized === "right" && !isNarrow();
  return { open: { ...layout.open, side: open }, maximized: covered ? null : layout.maximized };
}

function withoutDock(layout: Layout, dock: Dock): Partial<Layout> {
  return { open: { ...layout.open, [dock]: false }, maximized: layout.maximized === dock ? null : layout.maximized };
}
