import { type KeyboardEvent, useEffect, useRef } from "react";
import { nextPosition } from "@/lib/listKeys";
import { useLayoutStore } from "@/store/useLayoutStore";

/**
 * 사이드바 목록의 키보드 이동입니다. 화살표, PageUp, PageDown, Home, End 로 선택을 옮깁니다.
 *
 * 항목이 아니라 목록이 포커스를 받습니다. 배치의 `listFocus` 가 바뀌면 목록으로 포커스를 옮기고, 선택한 항목이 보이도록
 * 스크롤합니다. 선택한 항목에는 `selectedRef` 를 붙입니다.
 */
export function useListKeyboard({
  count,
  current,
  itemHeight,
  onSelect,
}: {
  count: number;
  /** 선택한 항목의 위치입니다. 없으면 -1 입니다. */
  current: number;
  itemHeight: number;
  onSelect: (index: number) => void;
}) {
  const listRef = useRef<HTMLDivElement>(null);
  const selectedRef = useRef<HTMLButtonElement>(null);
  const listFocus = useLayoutStore((state) => state.listFocus);

  const focusList = () => listRef.current?.focus();
  useEffect(() => {
    // 처음 화면에서는 포커스를 옮기지 않습니다.
    if (listFocus > 0) focusList();
  }, [listFocus]);
  useEffect(() => {
    selectedRef.current?.scrollIntoView({ block: "nearest" });
  }, [current, count]);

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const page = Math.max(1, Math.floor(event.currentTarget.clientHeight / itemHeight) - 1);
    const next = nextPosition(event.key, current, count, page);
    if (next === null) return;
    event.preventDefault();
    if (next !== current) onSelect(next);
  };

  return { listProps: { ref: listRef, tabIndex: 0, onKeyDown }, selectedRef, focusList };
}
