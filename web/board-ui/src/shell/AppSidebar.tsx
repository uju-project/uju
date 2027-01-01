import { createContext, useContext, useEffect } from "react";
import type { ReactNode } from "react";
import clsx from "clsx";
import { PanelLeftClose, PanelLeftOpen, X } from "lucide-react";
import { ICON_BUTTON } from "../controls/styles";
import { useMessages } from "../lib/i18n";
import { useNarrow } from "../lib/narrow";

const ko = { expand: "사이드바 펼치기", collapse: "사이드바 접기", close: "사이드바 닫기" };
const en: typeof ko = { expand: "Expand sidebar", collapse: "Collapse sidebar", close: "Close sidebar" };
const MESSAGES = { ko, en };

/** 좁은 화면에서 본문 위로 밀려 나오는 사이드바입니다. */
const DRAWER = clsx(
  "max-md:fixed max-md:inset-y-0 max-md:left-0 max-md:z-50 max-md:shadow-float",
  "max-md:transition-transform max-md:duration-200 motion-reduce:transition-none",
);

/** 폭을 끌어 바꾸는 사이드바가 좁은 화면에서 펼쳐졌을 때입니다. 본문을 밀지 않고 위에 겹칩니다. */
const OVERLAY = clsx(
  "max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-40 max-md:shadow-float",
  "max-md:!w-[min(20rem,calc(100vw-2.5rem))]",
);

const Collapsed = createContext(false);

/** 사이드바가 접혀 있는지입니다. 사이드바 안에 두는 부품이 이름표를 그릴지 정할 때 읽습니다. */
export function useSidebarCollapsed(): boolean {
  return useContext(Collapsed);
}

/** 사이드바와 설정 창이 함께 쓰는 항목 한 줄의 모양입니다. 높이 32px, 글자 13px, 켜진 항목은 채움 하나입니다. */
export function navItemClass(active: boolean): string {
  return clsx(
    "flex h-8 shrink-0 items-center gap-2.5 rounded-md text-left text-sm transition-colors",
    active ? "bg-tray font-medium text-ink" : "text-ink-secondary hover:bg-tray hover:text-ink",
  );
}

/**
 * 화면 왼쪽의 사이드바입니다. 모든 앱이 같은 모양으로 씁니다. 위에서부터 앱 아이콘과 이름, 접기 버튼, 앱이 넣는
 * 내용(`children`), 계정(`footer`)입니다.
 *
 * 접으면 폭 60px 에 아이콘만 남습니다. 펼친 폭은 240px 이고, 사이드바 안에 목록을 두는 보드는 `width` 로 폭을
 * 정합니다. `onCollapse` 가 없으면 접기 버튼을 그리지 않습니다.
 *
 * 좁은 화면(md 미만)의 동작은 둘입니다. `drawer` 를 주면 사이드바를 숨기고 위쪽 막대의 메뉴 버튼으로 화면 위에 겹쳐
 * 엽니다(`AppShell`). 이때는 늘 펼친 모양이고, 항목을 고르거나 바깥을 누르거나 Esc 를 누르면 닫습니다. `width` 를 준
 * 사이드바는 접은 폭만 남기고, 펼치면 본문을 밀지 않고 그 위에 겹쳐 뜹니다. 겹쳐 뜨는 기준은 사이드바를 감싼
 * 요소이므로 그 요소에 `relative` 를 둡니다.
 */
export function AppSidebar({
  name,
  mark,
  href,
  ariaLabel,
  collapsed: collapsedPref,
  onCollapse,
  width,
  drawer,
  onNavigate,
  footer,
  children,
}: {
  /** 앱 이름입니다. */
  name: string;
  /** 앱 아이콘입니다. 24px 로 그립니다. */
  mark: ReactNode;
  /** 앱 이름을 누르면 가는 주소입니다. 없으면 이름은 링크가 아닙니다. */
  href?: string;
  ariaLabel: string;
  collapsed: boolean;
  onCollapse?: (collapsed: boolean) => void;
  /** 펼친 폭(px)입니다. 주면 폭이 바뀔 때 움직임을 두지 않습니다(경계를 끌어 폭을 바꾸는 보드). */
  width?: number;
  /** 좁은 화면에서 겹쳐 여는 서랍의 상태입니다. */
  drawer?: { open: boolean; onClose: () => void };
  /** 사이드바 안의 링크를 누른 뒤 부릅니다(본문으로 포커스 옮기기). */
  onNavigate?: () => void;
  footer: ReactNode;
  children: ReactNode;
}) {
  const t = useMessages(MESSAGES);
  const narrow = useNarrow();
  const asDrawer = drawer !== undefined && narrow;
  // 좁은 화면에서 겹쳐 여는 서랍은 늘 펼친 모양입니다.
  const collapsed = collapsedPref && !asDrawer;
  const hidden = asDrawer && !drawer.open;

  const drawerOpen = asDrawer && drawer.open;
  const closeDrawer = drawer?.onClose;
  useEffect(() => {
    if (!drawerOpen || !closeDrawer) return;
    // 설정 창은 제 Esc 를 먼저 처리합니다.
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !document.querySelector("dialog[open]")) closeDrawer();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawerOpen, closeDrawer]);

  const brand = (
    <>
      <span className="grid size-6 shrink-0 place-items-center [&>*]:size-6">{mark}</span>
      <span className="truncate text-[15px] font-semibold leading-5 tracking-tight text-ink">{name}</span>
    </>
  );
  const brandClass = "flex min-w-0 items-center gap-2.5";
  return (
    <Collapsed.Provider value={collapsed}>
      {drawerOpen && <div className="fixed inset-0 z-40 bg-black/45" onClick={closeDrawer} aria-hidden="true" />}
      <aside
        aria-label={ariaLabel}
        // 숨긴 동안에는 키보드와 화면 낭독기가 지나가지 않게 합니다.
        inert={hidden}
        style={width !== undefined && !collapsed ? { width } : undefined}
        onClick={(event) => {
          if (!(event.target as HTMLElement).closest("a")) return;
          closeDrawer?.();
          onNavigate?.();
        }}
        className={clsx(
          "flex h-full shrink-0 flex-col border-r bg-page",
          collapsed ? "w-[60px]" : width === undefined && "w-60",
          drawer !== undefined && DRAWER,
          drawer !== undefined && (hidden ? "max-md:-translate-x-full max-md:shadow-none" : "max-md:translate-x-0"),
          drawer === undefined && width !== undefined && !collapsed && OVERLAY,
        )}
      >
        <div
          className={clsx(
            "flex h-14 shrink-0 items-center",
            collapsed ? "justify-center" : "justify-between pl-4 pr-3",
          )}
        >
          {!collapsed &&
            (href ? (
              <a href={href} className={brandClass}>
                {brand}
              </a>
            ) : (
              <span className={brandClass}>{brand}</span>
            ))}
          {asDrawer ? (
            <button type="button" aria-label={t.close} title={t.close} className={ICON_BUTTON} onClick={closeDrawer}>
              <X />
            </button>
          ) : (
            onCollapse && (
              <button
                type="button"
                aria-label={collapsed ? t.expand : t.collapse}
                aria-expanded={!collapsed}
                title={collapsed ? t.expand : t.collapse}
                className={ICON_BUTTON}
                onClick={() => onCollapse(!collapsed)}
              >
                {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
              </button>
            )
          )}
        </div>
        {children}
        <div className={clsx("shrink-0 border-t p-2", collapsed && "flex justify-center")}>{footer}</div>
      </aside>
      {drawer === undefined && width !== undefined && !collapsed && (
        <div className="hidden w-[60px] shrink-0 max-md:block" />
      )}
    </Collapsed.Provider>
  );
}

/**
 * 사이드바에서 화면이나 보기를 고르는 항목들의 묶음입니다. `fill` 이면 남는 높이를 차지하고 넘치면 스크롤합니다
 * (항목만 있는 사이드바). 아래에 목록을 더 두는 보드는 `fill` 을 주지 않습니다.
 */
export function SidebarNav({ ariaLabel, fill, children }: { ariaLabel: string; fill?: boolean; children: ReactNode }) {
  const collapsed = useSidebarCollapsed();
  return (
    <nav
      aria-label={ariaLabel}
      className={clsx(
        "flex flex-col gap-0.5",
        collapsed ? "items-center" : "px-2.5",
        // 스크롤 상자라 첫 항목의 포커스 고리가 위에서 잘리지 않게 4px 를 위로 당겨 여백으로 둡니다.
        fill ? "-mt-1 min-h-0 flex-1 overflow-y-auto pb-2 pt-1" : "shrink-0",
      )}
    >
      {children}
    </nav>
  );
}

/**
 * 사이드바의 항목 하나입니다. `href` 를 주면 화면을 옮기는 링크이고, 없으면 `onClick` 을 부르는 버튼입니다.
 *
 * 접은 사이드바에서는 아이콘만 그리고 이름을 툴팁으로 보입니다. `hint` 는 이름 오른쪽에 흐리게 적는 글자(단축키)이고,
 * `children` 은 그 위치에 두는 부품(개수 배지)입니다.
 */
export function SidebarLink({
  icon,
  label,
  active,
  href,
  onClick,
  onIntent,
  hint,
  title,
  children,
}: {
  icon?: ReactNode;
  label: string;
  active: boolean;
  href?: string;
  onClick?: () => void;
  /** 가리키거나 포커스를 줬을 때입니다(누르기 전에 그 화면을 미리 불러오기). */
  onIntent?: () => void;
  hint?: string;
  /** 툴팁입니다. 생략하면 접었을 때만 이름과 단축키를 보입니다. */
  title?: string;
  children?: ReactNode;
}) {
  const collapsed = useSidebarCollapsed();
  const className = clsx(navItemClass(active), collapsed ? "w-8 justify-center" : "px-2.5");
  const tip = title ?? (collapsed ? (hint ? `${label} (${hint})` : label) : undefined);
  const body = (
    <>
      {icon && <span className="grid shrink-0 place-items-center [&>svg]:size-4">{icon}</span>}
      {!collapsed && <span className="min-w-0 flex-1 truncate">{label}</span>}
      {!collapsed && hint && <span className="shrink-0 text-xs font-normal text-ink-muted">{hint}</span>}
      {!collapsed && children}
    </>
  );
  const intent = { onPointerEnter: onIntent, onFocus: onIntent };
  return href ? (
    <a
      href={href}
      aria-current={active ? "page" : undefined}
      aria-label={label}
      title={tip}
      className={className}
      onClick={onClick}
      {...intent}
    >
      {body}
    </a>
  ) : (
    <button
      type="button"
      aria-pressed={active}
      aria-label={label}
      title={tip}
      className={className}
      onClick={onClick}
      {...intent}
    >
      {body}
    </button>
  );
}
