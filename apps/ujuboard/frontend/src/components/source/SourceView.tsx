import { type MouseEvent, useMemo } from "react";
import { cn } from "@uju/board-ui/cn";
import type { Definition } from "@/api/types";
import { useBoardStore } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";
import { highlight } from "./highlight";
import "./source.css";

/**
 * 변수의 소스입니다. 다른 변수의 이름을 누르면 그 변수를 엽니다. 줄 번호, 안내선, 줄바꿈은 `source.css` 가 정합니다.
 */
export default function SourceView({ definition }: { definition: Definition }) {
  const html = useMemo(() => highlight(definition), [definition]);
  const wrap = useLayoutStore((state) => state.codeWrap);
  const selectVariable = useBoardStore((state) => state.selectVariable);

  const onClick = (event: MouseEvent) => {
    const { variable, field } = (event.target as Element).closest<HTMLElement>("[data-variable]")?.dataset ?? {};
    if (variable) selectVariable(variable, field);
  };
  return (
    <div
      className={cn("source h-full overflow-auto bg-background py-2", wrap && "source-wrap")}
      onClick={onClick}
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
