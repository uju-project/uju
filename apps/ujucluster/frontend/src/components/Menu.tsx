import {
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { Check } from "lucide-react";
import { cn } from "@uju/board-ui/cn";

interface TriggerProps {
  onClick: () => void;
  "aria-expanded": boolean;
  "aria-haspopup": "menu";
}

interface PopoverProps {
  /** 메뉴를 여닫는 버튼을 그립니다. */
  trigger: (props: TriggerProps) => ReactNode;
  /** 메뉴의 내용을 그립니다. 받은 함수를 부르면 닫힙니다. */
  children: (close: () => void) => ReactNode;
  /** 메뉴를 버튼의 왼쪽 끝(`start`)이나 오른쪽 끝(`end`)에 맞춥니다. */
  align?: "start" | "end";
  /** 메뉴를 버튼의 아래나 위에 폅니다. */
  side?: "bottom" | "top";
  className?: string;
}

/** 버튼 옆에 펴는 메뉴입니다. 바깥을 누르거나 Esc 를 누르면 닫습니다. */
export function Popover({ trigger, children, align = "end", side = "bottom", className }: PopoverProps) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const close = () => setOpen(false);
  useDismiss(open, root, close);
  useMenuFocus(open, menu);
  return (
    <div ref={root} className="relative inline-flex">
      {trigger({ onClick: () => setOpen(!open), "aria-expanded": open, "aria-haspopup": "menu" })}
      {open && (
        <div
          ref={menu}
          role="menu"
          onKeyDown={moveFocus}
          className={cn(
            "absolute z-40 min-w-[11rem] rounded-xl bg-popover p-1 shadow-float",
            side === "bottom" ? "top-full mt-1.5" : "bottom-full mb-1.5",
            align === "end" ? "right-0" : "left-0",
            className,
          )}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}

/** 화면 위의 점입니다. */
export interface Point {
  x: number;
  y: number;
}

/** 메뉴와 화면 끝 사이에 두는 간격(px)입니다. */
const MARGIN = 4;

/** 마우스 위치에 여는 메뉴입니다. 바깥을 누르거나 Esc 를 누를 때, 스크롤하거나 창의 크기를 바꿀 때 닫습니다. */
export function ContextMenu({ at, onClose, children }: { at: Point; onClose: () => void; children: ReactNode }) {
  const menu = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState(at);
  useDismiss(true, menu, onClose);
  useMenuFocus(true, menu);
  useLayoutEffect(() => {
    if (!menu.current) return;
    // 메뉴가 화면 밖으로 나가지 않게 옮깁니다.
    const { width, height } = menu.current.getBoundingClientRect();
    setPosition({
      x: Math.max(MARGIN, Math.min(at.x, window.innerWidth - width - MARGIN)),
      y: Math.max(MARGIN, Math.min(at.y, window.innerHeight - height - MARGIN)),
    });
  }, [at]);
  useEffect(() => {
    window.addEventListener("resize", onClose);
    window.addEventListener("scroll", onClose, true);
    return () => {
      window.removeEventListener("resize", onClose);
      window.removeEventListener("scroll", onClose, true);
    };
  }, [onClose]);
  return (
    <div
      ref={menu}
      role="menu"
      onKeyDown={moveFocus}
      style={{ left: position.x, top: position.y }}
      className="fixed z-50 min-w-[12rem] rounded-xl bg-popover p-1 shadow-float"
    >
      {children}
    </div>
  );
}

interface MenuItemProps {
  children: ReactNode;
  onSelect: () => void;
  disabled?: boolean;
  danger?: boolean;
  /** 여럿 가운데 하나를 고르는 항목에 줍니다. 고른 항목의 왼쪽에 표시를 그립니다. */
  checked?: boolean;
  /** 항목의 오른쪽에 적는 글입니다. */
  hint?: ReactNode;
}

export function MenuItem({ children, onSelect, disabled, danger, checked, hint }: MenuItemProps) {
  return (
    <button
      type="button"
      role={checked === undefined ? "menuitem" : "menuitemradio"}
      aria-checked={checked}
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        "flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-shell",
        "hover:bg-accent focus-visible:bg-accent focus-visible:outline-none",
        "disabled:pointer-events-none disabled:opacity-40",
        danger && "text-destructive",
      )}
    >
      {checked !== undefined && <Check className={cn("h-3.5 w-3.5 shrink-0", !checked && "invisible")} />}
      <span className="min-w-0 flex-1 truncate">{children}</span>
      {hint && <span className="shrink-0 text-shell-sm text-muted-foreground">{hint}</span>}
    </button>
  );
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <div className="truncate px-2.5 pb-1 pt-1.5 text-shell-sm font-medium text-muted-foreground">{children}</div>;
}

export function MenuSeparator() {
  return <div className="-mx-1 my-1 h-px bg-border" role="separator" />;
}

// =============================================================================
// 닫기와 포커스
// =============================================================================

/** 메뉴가 열려 있는 동안 바깥 클릭과 Esc 로 닫습니다. */
function useDismiss(open: boolean, root: RefObject<HTMLElement | null>, close: () => void) {
  const latest = useRef(close);
  latest.current = close;
  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) latest.current();
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      // 같은 Esc 로 상세 패널이나, 메뉴를 담은 <dialog> 가 함께 닫히지 않게 합니다.
      event.preventDefault();
      event.stopPropagation();
      latest.current();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open, root]);
}

const MENU_ITEMS = '[role^="menuitem"]:not(:disabled)';

/** 메뉴를 열면 첫 항목에 포커스를 두고, 닫으면 열기 전의 요소로 되돌립니다. */
function useMenuFocus(open: boolean, menu: RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return;
    const before = document.activeElement;
    const first = menu.current?.querySelector<HTMLElement>(`${MENU_ITEMS}, input:not(:disabled)`);
    first?.focus({ preventScroll: true });
    return () => {
      if (before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true });
    };
  }, [open, menu]);
}

/** 메뉴 안에서 위아래 화살표와 Home, End 로 항목을 옮깁니다. */
function moveFocus(event: ReactKeyboardEvent<HTMLElement>) {
  const items = [...event.currentTarget.querySelectorAll<HTMLElement>(MENU_ITEMS)];
  const current = items.indexOf(document.activeElement as HTMLElement);
  const targets: Record<string, number> = {
    ArrowDown: (current + 1) % items.length,
    ArrowUp: (current > 0 ? current : items.length) - 1,
    Home: 0,
    End: items.length - 1,
  };
  if (items.length === 0 || !(event.key in targets)) return;
  // 이 키가 작업 목록까지 가면 목록의 작업도 함께 바뀝니다.
  event.preventDefault();
  event.stopPropagation();
  items[targets[event.key]].focus();
}
