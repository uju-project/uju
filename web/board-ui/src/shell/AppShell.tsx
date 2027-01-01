import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import clsx from "clsx";
import { Menu } from "lucide-react";
import { useMessages } from "../lib/i18n";
import { WIDE_QUERY } from "../lib/narrow";
import { useStoredCollapsed } from "../lib/stored";
import { AppSidebar } from "./AppSidebar";

const ko = { skipToMain: "본문으로 건너뛰기", openMenu: "메뉴 열기" };
const en: typeof ko = { skipToMain: "Skip to content", openMenu: "Open menu" };
const MESSAGES = { ko, en };

/** 본문으로 건너뛰는 버튼입니다. 화면 위에 숨어 있다가 키보드 포커스를 받으면 내려옵니다. */
const SKIP_LINK = clsx(
  "fixed left-2 top-2 z-50 -translate-y-16 focus:translate-y-0",
  "rounded-md bg-primary px-3 py-1.5 text-sm font-medium text-on-primary",
);

/** 본문 요소의 id 입니다. 본문으로 건너뛰는 버튼과 메뉴가 포커스를 옮기는 대상입니다. */
export const MAIN_ID = "main";

/**
 * 화면을 옮겨 다니는 앱의 틀입니다. 왼쪽에 사이드바, 오른쪽에 본문을 둡니다.
 *
 * - 넓은 화면: 사이드바를 접고 펼 수 있고, 접었는지는 `collapsedKey` 로 브라우저 저장소에 둡니다.
 * - 좁은 화면(md 미만): 사이드바를 숨기고 위쪽 막대의 메뉴 버튼으로 화면 위에 겹쳐 엽니다.
 * - 메뉴의 링크를 누르면 포커스를 본문으로 옮깁니다. 그래야 바로 방향키와 PageDown 으로 본문이 움직입니다.
 * - 키보드로 들어오면 가장 먼저 닿는 버튼이 본문으로 건너뜁니다.
 *
 * 본문 요소는 앱이 `id={MAIN_ID} tabIndex={-1}` 로 그립니다.
 */
export function AppShell({
  name,
  mark,
  href,
  navLabel,
  collapsedKey,
  nav,
  footer,
  barActions,
  children,
}: {
  name: string;
  /** 앱 아이콘입니다. */
  mark: ReactNode;
  /** 앱 이름을 누르면 가는 주소입니다. */
  href?: string;
  /** 사이드바의 이름입니다(화면 낭독기). */
  navLabel: string;
  collapsedKey: string;
  /** 사이드바에 넣는 내용입니다(`SidebarNav`). */
  nav: ReactNode;
  /** 사이드바 맨 아래의 계정 버튼입니다(`SidebarAccount`). */
  footer: ReactNode;
  /** 좁은 화면의 위쪽 막대 오른쪽 끝에 두는 버튼입니다. */
  barActions?: ReactNode;
  children: ReactNode;
}) {
  const t = useMessages(MESSAGES);
  const [collapsed, setCollapsed] = useStoredCollapsed(collapsedKey);
  const [menuOpen, setMenuOpen] = useState(false);
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  const focusMain = useCallback(() => {
    const pressed = document.activeElement;
    // 새 화면이 그려진 다음에 옮깁니다. 새 화면이 제 입력 칸으로 포커스를 가져갔으면 그대로 둡니다.
    requestAnimationFrame(() => {
      const focused = document.activeElement;
      if (focused === pressed || focused === document.body) {
        document.getElementById(MAIN_ID)?.focus({ preventScroll: true });
      }
    });
  }, []);
  // 겹쳐 연 사이드바를 닫으면 포커스를 메뉴 버튼으로 돌려줍니다. 닫힌 사이드바는 포커스를 받지 못합니다.
  const menuButton = useRef<HTMLButtonElement>(null);
  const wasOpen = useRef(false);
  useEffect(() => {
    if (wasOpen.current && !menuOpen) menuButton.current?.focus();
    wasOpen.current = menuOpen;
  }, [menuOpen]);
  // 넓은 화면으로 바뀌면 겹쳐 연 상태를 지웁니다.
  useEffect(() => {
    const wide = window.matchMedia(WIDE_QUERY);
    wide.addEventListener("change", closeMenu);
    return () => wide.removeEventListener("change", closeMenu);
  }, [closeMenu]);

  return (
    <div className="flex h-full max-md:flex-col">
      {/* 포커스를 받을 때만 보입니다. 해시 주소를 쓰는 앱은 `#main` 링크를 쓸 수 없어 버튼으로 포커스를 옮깁니다. */}
      <button type="button" onClick={() => document.getElementById(MAIN_ID)?.focus()} className={SKIP_LINK}>
        {t.skipToMain}
      </button>
      <div className="flex h-12 shrink-0 items-center gap-1 border-b bg-page px-1.5 md:hidden">
        <button
          ref={menuButton}
          type="button"
          onClick={() => setMenuOpen(true)}
          aria-label={t.openMenu}
          title={t.openMenu}
          className={clsx(
            "grid size-10 place-items-center rounded-md text-ink-muted",
            "transition-colors hover:bg-tray hover:text-ink",
          )}
        >
          <Menu className="size-5" />
        </button>
        <span className="grid size-5 place-items-center [&>*]:size-5">{mark}</span>
        <span className="min-w-0 flex-1 truncate pl-1 text-[15px] font-semibold tracking-tight text-ink">{name}</span>
        {barActions}
      </div>
      <AppSidebar
        name={name}
        mark={mark}
        href={href}
        ariaLabel={navLabel}
        collapsed={collapsed}
        onCollapse={setCollapsed}
        drawer={{ open: menuOpen, onClose: closeMenu }}
        onNavigate={focusMain}
        footer={footer}
      >
        {nav}
      </AppSidebar>
      {/* 사이드바를 겹쳐 연 동안에는 뒤의 화면이 키보드 포커스를 받지 않게 합니다. 배치에는 끼지 않습니다. */}
      <div className="contents" inert={menuOpen}>
        {children}
      </div>
    </div>
  );
}
