import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import clsx from "clsx";
import { useMessages } from "./lib/i18n";

const ko = { refreshing: "갱신 중" };
const en: typeof ko = { refreshing: "Refreshing" };
const MESSAGES = { ko, en };

/** 컨트롤 줄까지 붙는 화면 폭입니다(Tailwind `md`). */
const STICKY_CONTROLS_QUERY = "(min-width: 768px)";

/** 본문의 가로 폭과 양옆 여백입니다. 화면 머리와 본문이 같은 값을 써서 왼쪽 끝이 한 줄로 맞습니다. */
const FRAME = "mx-auto max-w-[1600px] px-6";

/**
 * 화면 머리입니다. 제목 줄과 그 아래의 컨트롤 줄(`children`)이 스크롤해도 위에 붙어 남습니다. 좁은 화면에서는 제목
 * 줄만 붙고 컨트롤 줄은 본문과 함께 올라갑니다.
 *
 * 제목은 `묶음 / 화면` 으로 적습니다. 묶음(`group`)은 사이드바에서 그 화면이 속한 묶음의 이름입니다. 오른쪽 끝의
 * `actions` 는 그 화면의 동작 버튼입니다.
 *
 * 붙어 있는 높이는 `--page-header-height` 로 알립니다(카드의 붙는 머리와 표 머리가 그 아래에 붙습니다).
 */
export function PageHeader({
  title,
  group,
  refreshing = false,
  actions,
  children,
}: {
  title: string;
  group?: string;
  refreshing?: boolean;
  actions?: ReactNode;
  children?: ReactNode;
}) {
  const t = useMessages(MESSAGES);
  const titleRef = useRef<HTMLDivElement>(null);
  const controlsRef = useRef<HTMLDivElement>(null);
  const hasControls = children != null && children !== false;

  useEffect(() => {
    const titleBar = titleRef.current;
    if (!titleBar) return;
    const style = document.documentElement.style;
    const wide = window.matchMedia(STICKY_CONTROLS_QUERY);

    const updateHeight = () => {
      const titleHeight = titleBar.offsetHeight;
      const controlsHeight = wide.matches ? (controlsRef.current?.offsetHeight ?? 0) : 0;
      // 두 줄 사이로 본문이 비치지 않게 컨트롤 줄을 제목 줄에 1px 겹쳐 붙입니다.
      style.setProperty("--page-title-height", `${titleHeight - 1}px`);
      style.setProperty("--page-header-height", `${titleHeight + Math.max(controlsHeight - 1, 0)}px`);
    };
    updateHeight();

    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(updateHeight);
    observer?.observe(titleBar);
    if (controlsRef.current) observer?.observe(controlsRef.current);
    wide.addEventListener("change", updateHeight);
    return () => {
      observer?.disconnect();
      wide.removeEventListener("change", updateHeight);
      style.removeProperty("--page-title-height");
      style.removeProperty("--page-header-height");
    };
  }, [hasControls]);

  return (
    <>
      <div ref={titleRef} className={clsx("sticky top-0 z-30 bg-page/95 backdrop-blur", !hasControls && "border-b")}>
        <header className={clsx(FRAME, "flex min-w-0 items-center gap-3 pt-5", hasControls ? "pb-3" : "pb-4")}>
          <h1 className="flex min-w-0 items-baseline gap-2 text-xl tracking-tight">
            {group && (
              <>
                <span className="whitespace-nowrap text-ink-muted">{group}</span>
                <span className="text-ink-muted/40" aria-hidden="true">
                  /
                </span>
              </>
            )}
            <span className="truncate font-semibold text-ink">{title}</span>
          </h1>
          {refreshing && (
            <span
              className={clsx(
                "inline-block size-3.5 shrink-0 animate-spin rounded-full",
                "border-2 border-ink-muted border-t-transparent",
              )}
              role="status"
              aria-label={t.refreshing}
            />
          )}
          {actions && <div className="ml-auto flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      </div>
      {hasControls && (
        <div
          ref={controlsRef}
          // `top` 은 붙을 때만 둡니다. 좁은 화면의 `relative` 에 두면 그만큼 아래로 밀려 본문을 덮습니다.
          className={clsx(
            "relative z-20 border-b bg-page/95 backdrop-blur",
            "md:sticky md:top-[var(--page-title-height,0px)] md:z-30",
          )}
        >
          <div className={clsx(FRAME, "pb-4")}>{children}</div>
        </div>
      )}
    </>
  );
}

/** 화면 머리 아래의 본문입니다. 화면 머리와 같은 폭과 양옆 여백을 씁니다. */
export function PageBody({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={clsx(FRAME, "py-5", className)}>{children}</div>;
}
