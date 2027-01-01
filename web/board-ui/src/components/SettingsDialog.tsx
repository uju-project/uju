import { type KeyboardEvent, type ReactNode, useEffect, useRef } from "react";
import { X } from "lucide-react";
import { cn } from "../lib/cn";
import { useMessages } from "../lib/i18n";

const ko = { settings: "설정", sections: "설정의 분류", closeSettings: "설정 닫기", close: "닫기 (Esc)" };
const en: typeof ko = {
  settings: "Settings",
  sections: "Settings sections",
  closeSettings: "Close settings",
  close: "Close (Esc)",
};
const MESSAGES = { ko, en };

/** 설정의 분류 하나입니다. `content` 는 그 분류를 골랐을 때만 그립니다. */
export interface SettingsSection<K extends string> {
  key: K;
  label: string;
  icon: ReactNode;
  content: ReactNode;
}

interface SettingsDialogProps<K extends string> {
  sections: SettingsSection<K>[];
  section: K;
  onSection: (section: K) => void;
  onClose: () => void;
}

/**
 * 지금 화면 위에 여는 설정 창입니다. 왼쪽에서 분류를 고릅니다. 그리면 열리고, Esc 나 닫기 버튼, 창의 바깥을 누르면
 * 닫힙니다.
 *
 * 분류의 내용은 앱이 정합니다. 앱마다 같은 설정은 `settings.tsx` 에 있습니다.
 */
export function SettingsDialog<K extends string>({ sections, section, onSection, onClose }: SettingsDialogProps<K>) {
  const t = useMessages(MESSAGES);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);
  // `close()` 로 닫으면 창을 열기 전에 있던 요소로 브라우저가 포커스를 되돌립니다.
  const close = () => dialog.current?.close();
  const pressedOutside = useRef(false);
  const current = sections.find(({ key }) => key === section) ?? sections[0];
  return (
    <dialog
      ref={dialog}
      aria-label={t.settings}
      onClose={onClose}
      // 바깥을 누르면 target 이 dialog 자신입니다. 안에서 누르기 시작해 밖에서 놓은 클릭으로는 닫지 않습니다.
      onMouseDown={(event) => {
        pressedOutside.current = event.target === dialog.current;
      }}
      onClick={(event) => {
        if (event.target === dialog.current && pressedOutside.current) close();
      }}
      className={cn(
        "h-[min(38rem,calc(100dvh-2rem))] w-[min(54rem,calc(100vw-2rem))] max-w-none overflow-hidden rounded-2xl",
        "bg-popover p-0 shadow-float backdrop:bg-black/45",
        "max-sm:h-[100dvh] max-sm:max-h-none max-sm:w-screen max-sm:rounded-none",
      )}
    >
      <div className="flex h-full flex-col sm:flex-row">
        <div
          className={cn(
            "flex shrink-0 flex-col gap-3 border-border bg-sidebar p-3 max-sm:border-b",
            "sm:w-52 sm:border-r sm:p-4",
          )}
        >
          <div className="flex items-center justify-between">
            <h2 className="px-2 text-base font-semibold tracking-tight">{t.settings}</h2>
            <CloseButton className="sm:hidden" onClick={close} />
          </div>
          <SectionTabs label={t.sections} sections={sections} current={current.key} onSection={onSection} />
        </div>
        <div className="flex min-h-0 min-w-0 flex-1 flex-col" role="tabpanel" aria-label={current.label}>
          <div className="flex h-14 shrink-0 items-center justify-between pl-6 pr-3 max-sm:hidden">
            <h3 className="text-base font-semibold tracking-tight">{current.label}</h3>
            <CloseButton onClick={close} />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 pt-4 sm:px-6 sm:pt-1">{current.content}</div>
        </div>
      </div>
    </dialog>
  );
}

const STEPS: Record<string, number> = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 };

interface SectionTabsProps<K extends string> {
  label: string;
  sections: SettingsSection<K>[];
  current: K;
  onSection: (section: K) => void;
}

/** 분류를 고르는 탭입니다. 화살표 키로 옆 분류로 옮깁니다. */
function SectionTabs<K extends string>({ label, sections, current, onSection }: SectionTabsProps<K>) {
  const move = (event: KeyboardEvent<HTMLElement>) => {
    const step = STEPS[event.key];
    if (step === undefined) return;
    event.preventDefault();
    const next = (sections.findIndex(({ key }) => key === current) + step + sections.length) % sections.length;
    onSection(sections[next].key);
    (event.currentTarget.children[next] as HTMLElement).focus();
  };
  return (
    <div className="flex gap-1 overflow-x-auto sm:flex-col" role="tablist" aria-label={label} onKeyDown={move}>
      {sections.map(({ key, label, icon }) => (
        <button
          key={key}
          type="button"
          role="tab"
          tabIndex={key === current ? 0 : -1}
          aria-selected={key === current}
          className={cn(
            "flex h-9 shrink-0 items-center gap-2.5 rounded-lg px-2.5 text-shell transition-colors",
            "[&>svg]:h-4 [&>svg]:w-4",
            key === current
              ? "bg-accent font-medium text-foreground"
              : "text-muted-foreground hover:bg-accent/60 hover:text-foreground",
          )}
          onClick={() => onSection(key)}
        >
          {icon}
          {label}
        </button>
      ))}
    </div>
  );
}

function CloseButton({ className, onClick }: { className?: string; onClick: () => void }) {
  const t = useMessages(MESSAGES);
  return (
    <button
      type="button"
      aria-label={t.closeSettings}
      title={t.close}
      className={cn(
        "flex h-9 w-9 items-center justify-center rounded-lg text-muted-foreground",
        "hover:bg-accent hover:text-foreground",
        className,
      )}
      onClick={onClick}
    >
      <X className="h-[18px] w-[18px]" />
    </button>
  );
}
