// 화면에서 고른 것입니다. 고른 변수와 그 기록은 브라우저에 기억합니다.

import { create } from "zustand";
import { persist } from "zustand/middleware";
import {
  currentSelection,
  EMPTY_HISTORY,
  pruneHistory,
  pushSelection,
  stepHistory,
  type SelectionHistory,
} from "./selectionHistory";

interface BoardState {
  /** 고른 변수들의 기록입니다. 지금 변수는 `useVariable` 로 읽습니다. */
  history: SelectionHistory;
  /** 고른 Record 필드입니다. null 이면 스칼라 필드들을 함께 봅니다. */
  field: string | null;
  /** 배열의 축마다 고른 번호입니다. null 이거나 없는 축은 전부 봅니다. */
  picked: (number | null)[];
  /** 표 탭에 연 표입니다. */
  table: string | null;
  /** 마지막 「계산」 뒤에 저장한 표가 바뀌었습니다. */
  tablesChanged: boolean;
  /** 서버가 실행 탭의 값을 바꿀 때마다 1 씩 늘어납니다. 실행 탭은 이 값이 바뀌면 입력칸을 다시 채웁니다. */
  inputsRevision: number;

  selectVariable: (name: string, field?: string | null) => void;
  setField: (field: string | null) => void;
  pickIndex: (axis: number, index: number | null) => void;
  /** 선택 기록에서 `delta` 만큼 뒤(-1)나 앞(+1)으로 갑니다. */
  step: (delta: number) => void;
  /** 그래프에 없는 변수를 기록에서 뺍니다. */
  keepVariables: (names: Set<string>) => void;
}

const WHOLE = { field: null, picked: [] };

export const useBoardStore = create<BoardState>()(
  persist(
    (set) => {
      /** 기록을 바꿉니다. 지금 변수가 바뀌면 필드와 축 선택을 처음으로 되돌립니다. */
      const change = (next: (history: SelectionHistory) => SelectionHistory) =>
        set((state) => {
          const history = next(state.history);
          const same = currentSelection(history) === currentSelection(state.history);
          return same ? { history } : { history, ...WHOLE };
        });

      return {
        history: EMPTY_HISTORY,
        ...WHOLE,
        table: null,
        tablesChanged: false,
        inputsRevision: 0,

        selectVariable: (name, field = null) =>
          set((state) => ({ history: pushSelection(state.history, name), field, picked: [] })),
        setField: (field) => set({ field, picked: [] }),
        pickIndex: (axis, index) =>
          set((state) => {
            const picked = Array.from({ length: Math.max(state.picked.length, axis + 1) }, (_, i) =>
              i === axis ? index : (state.picked[i] ?? null),
            );
            return { picked };
          }),
        step: (delta) => change((history) => stepHistory(history, delta)),
        keepVariables: (names) => change((history) => pruneHistory(history, names)),
      };
    },
    {
      name: "ujuboard.selection",
      partialize: ({ history, field, picked }) => ({ history, field, picked }),
    },
  ),
);

/** 지금 고른 변수입니다. */
export function useVariable(): string | null {
  return useBoardStore((state) => currentSelection(state.history));
}
