// 검색창 아래에 펼치는 목록이 함께 쓰는 부품입니다. 상단의 변수 검색과 `Combobox` 가 씁니다.

import { Fragment, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { nextPosition } from "@/lib/listKeys";

/** PageUp 과 PageDown 한 번에 옮기는 항목 수입니다. */
const PAGE = 10;

/**
 * 검색창의 키로 목록을 고릅니다. 화살표, PageUp, PageDown 으로 옮기고, Enter 로 고르고, Esc 로 닫습니다.
 *
 * 포커스는 검색창에 있습니다. 가리키는 항목(`active`)에는 `activeRef` 를 붙입니다. 그 항목이 보이도록 스크롤합니다.
 */
export function useOptions({
  count,
  onChoose,
  onClose,
}: {
  count: number;
  onChoose: (index: number) => void;
  onClose: () => void;
}) {
  const [pointed, setActive] = useState(0);
  const active = Math.min(pointed, count - 1);
  const activeRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // 최근 브라우저에서는 스크롤 함수가 Promise 를 반환합니다. 효과는 정리 함수만 반환할 수 있습니다.
    activeRef.current?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const onKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    // 한글을 조합하는 동안의 Enter 는 글자를 확정하는 키입니다. Home 과 End 는 검색창의 커서를 옮깁니다.
    if (event.nativeEvent.isComposing || event.key === "Home" || event.key === "End") return;
    if (event.key === "Escape") return onClose();
    const next = event.key === "Enter" ? active : nextPosition(event.key, active, count, PAGE);
    if (next === null || next < 0) return;
    event.preventDefault();
    if (event.key === "Enter") onChoose(next);
    else setActive(next);
  };

  return { active, activeRef, setActive, onKeyDown };
}

/** 검색어와 일치한 글자(`positions`)를 강조한 글입니다. */
export function Highlighted({ text, positions }: { text: string; positions: number[] }) {
  const matched = new Set(positions);
  // 이어서 일치한 글자는 한 묶음으로 그립니다.
  const parts = text.split("").reduce<{ text: string; hit: boolean }[]>((groups, letter, i) => {
    const last = groups[groups.length - 1];
    if (last?.hit === matched.has(i)) last.text += letter;
    else groups.push({ text: letter, hit: matched.has(i) });
    return groups;
  }, []);
  return parts.map((part, i) =>
    part.hit ? (
      <mark key={i} className="bg-transparent font-semibold text-primary">
        {part.text}
      </mark>
    ) : (
      <Fragment key={i}>{part.text}</Fragment>
    ),
  );
}
