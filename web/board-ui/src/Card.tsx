import { useEffect, useRef } from "react";
import type { ReactNode, Ref } from "react";
import clsx from "clsx";

/**
 * 카드입니다. 옅은 종이색 바탕 위에 테두리 없는 흰 면으로 놓입니다. 제목은 왼쪽, 그 카드의 컨트롤(`actions`)은
 * 오른쪽에 둡니다. 카드 안에 카드를 넣지 않습니다.
 *
 * `stickyHeader` 면 넓은 화면에서 스크롤하는 동안 카드 머리가 화면 머리(`PageHeader`) 아래에 붙습니다. 머리의 높이는
 * 카드의 `--sticky-section-header-height` 로 알려 안의 표 머리가 그 아래에 붙게 합니다. `anchorId` 는 화면 안의 목차가
 * 옮겨 오는 위치로 쓸 때의 id 입니다.
 */
export function Card({
  title,
  actions,
  children,
  className,
  stickyHeader = false,
  anchorId,
  ref,
}: {
  title?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  stickyHeader?: boolean;
  anchorId?: string;
  ref?: Ref<HTMLElement>;
}) {
  const container = useRef<HTMLElement | null>(null);
  const header = useRef<HTMLElement>(null);
  useEffect(() => {
    const card = container.current;
    const head = header.current;
    if (!stickyHeader || !card || !head) return;
    const update = () => card.style.setProperty("--sticky-section-header-height", `${head.offsetHeight}px`);
    update();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(update);
    observer.observe(head);
    return () => observer.disconnect();
  }, [stickyHeader]);

  return (
    <section
      ref={(node) => {
        container.current = node;
        if (typeof ref === "function") ref(node);
        else if (ref) ref.current = node;
      }}
      id={anchorId}
      tabIndex={anchorId ? -1 : undefined}
      className={clsx(
        "flex min-w-0 flex-col gap-4 rounded-xl bg-surface p-5 shadow-card",
        // 붙어 있는 화면 머리에 가리지 않게 위 여백을 두고 포커스를 받습니다.
        anchorId && "scroll-mt-[calc(var(--page-header-height,0px)+12px)] outline-none",
        className,
      )}
    >
      {(title || actions) && (
        <header
          ref={header}
          style={stickyHeader ? { top: "var(--page-header-height, 0px)" } : undefined}
          // 제목과 컨트롤이 한 줄에 못 들어가면 컨트롤이 통째로 아래 줄로 내려갑니다(제목은 접히지 않습니다).
          className={clsx(
            "flex flex-wrap items-center justify-between gap-x-3 gap-y-2",
            // 붙는 머리는 카드의 안쪽 여백까지 덮으므로 위 모서리를 카드와 같이 둥글립니다.
            stickyHeader && "xl:sticky xl:z-20 xl:-mx-5 xl:-mt-5 xl:rounded-t-xl xl:px-5 xl:pb-3 xl:pt-5",
            stickyHeader && "xl:border-b xl:bg-surface/95 xl:backdrop-blur",
          )}
        >
          {title ? <h2 className="text-base font-semibold text-ink">{title}</h2> : <span />}
          {actions && (
            <div className="ml-auto flex min-w-0 max-w-full flex-wrap items-center justify-end gap-2">{actions}</div>
          )}
        </header>
      )}
      {children}
    </section>
  );
}
