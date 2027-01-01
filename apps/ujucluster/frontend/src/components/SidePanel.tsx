import { type CSSProperties, type MouseEvent, type ReactNode, useRef } from "react";
import { Maximize2, Minimize2, X } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { startResize } from "@uju/board-ui/resize";
import { IconButton } from "@/components/ui/button";

const ko = {
  panel: "상세 패널",
  resize: "패널 폭 조절",
  sideBySide: "목록과 나란히 보기",
  wide: "넓게 보기",
  close: "패널 닫기",
};
const en: typeof ko = {
  panel: "Detail panel",
  resize: "Resize panel",
  sideBySide: "Show beside the list",
  wide: "Use full width",
  close: "Close panel",
};
const MESSAGES = { ko, en };

/** 패널과, 패널 옆의 목록을 이보다 좁게 줄이지 않습니다(px). */
export const PANEL_MIN_WIDTH = 380;
const LIST_MIN_WIDTH = 320;

/** 패널의 크기와, 그 크기를 바꾸고 닫는 함수입니다. 목록 화면이 정합니다. */
export interface PanelFrame {
  width: number;
  /** 참이면 목록을 가리고 전체를 씁니다. */
  wide: boolean;
  onWidth: (width: number) => void;
  onWide: (wide: boolean) => void;
  onClose: () => void;
}

interface SidePanelProps {
  frame: PanelFrame;
  title: ReactNode;
  /** 제목 오른쪽의 버튼입니다. */
  actions?: ReactNode;
  /** 닫기 버튼의 툴팁입니다. */
  closeHint: string;
  children: ReactNode;
}

/** 목록의 오른쪽에 여는 패널입니다. 왼쪽 경계를 끌어 폭을 바꿉니다. 좁은 화면에서는 언제나 목록을 가립니다. */
export function SidePanel({ frame, title, actions, closeHint, children }: SidePanelProps) {
  const t = useMessages(MESSAGES);
  const { width, wide, onWidth, onWide, onClose } = frame;
  const panel = useRef<HTMLElement>(null);
  const resize = (event: MouseEvent) => {
    if (!panel.current?.parentElement) return;
    const max = Math.max(PANEL_MIN_WIDTH, panel.current.parentElement.clientWidth - LIST_MIN_WIDTH);
    startResize(event, { axis: "x", from: panel.current.offsetWidth, min: PANEL_MIN_WIDTH, max, scale: -1 }, onWidth);
  };
  return (
    <aside
      ref={panel}
      aria-label={t.panel}
      style={{ "--width": `${width}px` } as CSSProperties}
      className={cn(
        "absolute inset-0 z-20 flex min-w-0 flex-col bg-card",
        !wide && "lg:relative lg:inset-auto lg:z-auto lg:w-[var(--width)] lg:max-w-[calc(100%-20rem)] lg:shrink-0",
      )}
    >
      {!wide && (
        <div
          className="ide-resizer-x absolute inset-y-0 left-0 hidden lg:block"
          onMouseDown={resize}
          role="separator"
          aria-orientation="vertical"
          aria-label={t.resize}
        />
      )}
      <header className="flex h-14 shrink-0 items-center gap-1 border-b border-border pl-5 pr-3">
        <div className="min-w-0 flex-1">{title}</div>
        {actions}
        <IconButton label={wide ? t.sideBySide : t.wide} className="max-lg:hidden" onClick={() => onWide(!wide)}>
          {wide ? <Minimize2 /> : <Maximize2 />}
        </IconButton>
        <IconButton label={t.close} title={closeHint} onClick={onClose}>
          <X />
        </IconButton>
      </header>
      {/* tabIndex 가 있어야 본문을 눌렀을 때 포커스가 옮겨 와 화살표 키가 목록 대신 본문을 스크롤합니다. */}
      <div data-panel-body tabIndex={-1} className="min-h-0 flex-1 overflow-y-auto outline-none">
        {children}
      </div>
    </aside>
  );
}

/** 패널의 제목입니다. */
export function PanelTitle({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span className="min-w-0 truncate text-base font-semibold tracking-tight" title={title}>
      {children}
    </span>
  );
}
