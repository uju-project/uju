import { createContext, type ReactNode, useContext } from "react";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { cn } from "../lib/cn";
import { useMessages } from "../lib/i18n";

const ko = { expand: "사이드바 펼치기", collapse: "사이드바 접기" };
const en: typeof ko = { expand: "Expand sidebar", collapse: "Collapse sidebar" };
const MESSAGES = { ko, en };

/** 사이드바를 접었는지입니다. 사이드바 안의 부품이 이름을 그릴지 정합니다. */
const Collapsed = createContext(false);

interface AppSidebarProps {
  /** 앱의 이름입니다. */
  name: string;
  /** 앱의 아이콘입니다. 24px 로 그립니다. */
  mark: ReactNode;
  /** 앱의 이름을 누르면 여는 주소입니다. 없으면 이름은 링크가 아닙니다. */
  href?: string;
  onBrandClick?: () => void;
  ariaLabel: string;
  collapsed: boolean;
  /** 접기 버튼이 부르는 함수입니다. 없으면 버튼을 그리지 않습니다. */
  onCollapse?: (collapsed: boolean) => void;
  /** 펼친 폭(px)입니다. 사용자가 폭을 바꿀 수 있는 앱이 줍니다. 없으면 240px 입니다. */
  width?: number;
  footer: ReactNode;
  children: ReactNode;
}

/**
 * 화면 왼쪽의 사이드바입니다. 위에서부터 앱의 이름, 앱마다의 내용(`children`), 계정(`footer`)입니다. 접으면 아이콘만
 * 남습니다.
 *
 * `width` 를 준 사이드바는 좁은 화면(md 미만)에서 펼치면 본문 위에 겹칩니다. 부모 요소에 `relative` 가 있어야 합니다.
 */
export function AppSidebar({ collapsed, width, ariaLabel, footer, children, ...header }: AppSidebarProps) {
  const overlays = width !== undefined && !collapsed;
  return (
    <Collapsed.Provider value={collapsed}>
      <aside
        aria-label={ariaLabel}
        style={overlays ? { width } : undefined}
        className={cn(
          "flex h-full shrink-0 flex-col border-r border-border bg-sidebar",
          collapsed ? "w-[60px]" : "w-60",
          // 경계를 끌어 폭을 바꾸는 사이드바는 마우스를 바로 따라갑니다.
          width === undefined && "transition-[width] duration-200 ease-out motion-reduce:transition-none",
          overlays && "max-md:absolute max-md:inset-y-0 max-md:left-0 max-md:z-40 max-md:shadow-float",
          overlays && "max-md:!w-[min(20rem,calc(100vw-2.5rem))]",
        )}
      >
        <Header collapsed={collapsed} {...header} />
        {children}
        <div className={cn("shrink-0 border-t border-border p-2", collapsed && "flex justify-center")}>{footer}</div>
      </aside>
      {/* 겹친 사이드바 아래의 본문이 움직이지 않도록 접은 폭만큼 비워 둡니다. */}
      {overlays && <div className="hidden w-[60px] shrink-0 max-md:block" />}
    </Collapsed.Provider>
  );
}

type HeaderProps = Pick<AppSidebarProps, "name" | "mark" | "href" | "onBrandClick" | "collapsed" | "onCollapse">;

function Header({ name, mark, href, onBrandClick, collapsed, onCollapse }: HeaderProps) {
  const t = useMessages(MESSAGES);
  const label = collapsed ? t.expand : t.collapse;
  const Brand = href ? "a" : "span";
  return (
    <div
      className={cn("flex h-14 shrink-0 items-center", collapsed ? "justify-center" : "justify-between pl-4 pr-2.5")}
    >
      {!collapsed && (
        <Brand href={href} onClick={onBrandClick} className="flex min-w-0 items-center gap-2.5">
          <span className="shrink-0 [&>*]:h-6 [&>*]:w-6">{mark}</span>
          <span className="truncate text-[15px] font-semibold leading-5 tracking-tight text-foreground">{name}</span>
        </Brand>
      )}
      {onCollapse && (
        <button
          type="button"
          aria-label={label}
          aria-expanded={!collapsed}
          title={label}
          className={cn(
            "flex h-9 w-9 shrink-0 items-center justify-center rounded-lg text-muted-foreground transition-colors",
            "hover:bg-accent hover:text-foreground [&>svg]:h-[18px] [&>svg]:w-[18px]",
          )}
          onClick={() => onCollapse(!collapsed)}
        >
          {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
        </button>
      )}
    </div>
  );
}

/** 화면이나 보기를 고르는 항목(`SidebarLink`)의 묶음입니다. */
export function SidebarNav({ ariaLabel, children }: { ariaLabel: string; children: ReactNode }) {
  const collapsed = useContext(Collapsed);
  return (
    <nav aria-label={ariaLabel} className={cn("flex shrink-0 flex-col gap-0.5", collapsed ? "items-center" : "px-2.5")}>
      {children}
    </nav>
  );
}

interface SidebarLinkProps {
  icon: ReactNode;
  label: string;
  active: boolean;
  /** 다른 화면으로 가는 주소입니다. 없으면 버튼입니다. */
  href?: string;
  onClick?: () => void;
  /** 이름 오른쪽에 흐리게 적는 단축키입니다. */
  hint?: string;
  /** 접었을 때의 툴팁입니다. 생략하면 이름과 단축키입니다. */
  title?: string;
  /** 이름 오른쪽의 부품입니다(개수 배지). */
  children?: ReactNode;
}

export function SidebarLink({ icon, label, active, href, onClick, hint, title, children }: SidebarLinkProps) {
  const collapsed = useContext(Collapsed);
  const common = {
    "aria-label": label,
    title: collapsed ? (title ?? (hint ? `${label} (${hint})` : label)) : undefined,
    onClick,
    className: cn(
      "flex h-9 shrink-0 items-center gap-2.5 rounded-lg text-left text-shell transition-colors",
      "[&>svg]:h-[18px] [&>svg]:w-[18px] [&>svg]:shrink-0",
      collapsed ? "w-9 justify-center" : "px-2.5",
      active
        ? "bg-accent font-medium text-foreground"
        : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
    ),
  };
  const content = (
    <>
      {icon}
      {!collapsed && (
        <>
          <span className="min-w-0 flex-1 truncate">{label}</span>
          {hint && <span className="shrink-0 text-shell-sm font-normal text-muted-foreground/80">{hint}</span>}
          {children}
        </>
      )}
    </>
  );
  return href ? (
    <a href={href} aria-current={active ? "page" : undefined} {...common}>
      {content}
    </a>
  ) : (
    <button type="button" aria-pressed={active} {...common}>
      {content}
    </button>
  );
}
