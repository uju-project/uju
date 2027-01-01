import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import clsx from "clsx";
import { Check, ChevronDown } from "lucide-react";
import { CONTROL, MENU, MENU_ITEM } from "./styles";

/** 값 하나를 고르는 목록 버튼. 누르면 아래로 목록이 열리고, 바깥을 누르거나 Esc 로 닫힙니다.
 *
 * 브라우저의 `<select>` 는 열린 목록이 운영체제 모양이라 다른 컨트롤(세그먼트의 값 목록, 날짜 고르기)과 어긋나서
 * 쓰지 않습니다. 열린 목록은 세그먼트의 값 목록과 같은 모양입니다. 위·아래 화살표로 옮기고 Enter 로 고릅니다. */
export function SelectMenu<T extends string>({
  value,
  options,
  onChange,
  ariaLabel,
  placeholder,
  className,
  align = "left",
  disabled,
}: {
  /** 아직 고르지 않았으면 null 입니다. */
  value: T | null;
  /** `meta` 는 이름 오른쪽에 흐리게 적는 값(개수)입니다. */
  options: { value: T; label: string; meta?: string }[];
  onChange: (value: T) => void;
  ariaLabel: string;
  /** 고르지 않았을 때 버튼에 흐리게 적는 글입니다. */
  placeholder?: string;
  disabled?: boolean;
  /** 버튼의 폭 클래스 (예: `w-44`). */
  className?: string;
  /** 열린 목록을 맞추는 쪽. 화면 오른쪽 끝에 놓인 버튼은 `right` 로 둡니다. */
  align?: "left" | "right";
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const current = options.find((option) => option.value === value);

  useEffect(() => {
    if (!open) return;
    const list = listRef.current;
    (
      list?.querySelector<HTMLElement>('[aria-selected="true"]') ?? list?.querySelector<HTMLElement>('[role="option"]')
    )?.focus();
    const onPointer = (event: PointerEvent) => {
      if (!rootRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", onPointer);
    return () => document.removeEventListener("pointerdown", onPointer);
  }, [open]);

  function close() {
    setOpen(false);
    buttonRef.current?.focus();
  }

  function onListKeyDown(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      close();
      return;
    }
    if (event.key === "Tab") {
      setOpen(false);
      return;
    }
    const items = Array.from(listRef.current?.querySelectorAll<HTMLElement>('[role="option"]') ?? []);
    const index = items.indexOf(document.activeElement as HTMLElement);
    const target =
      event.key === "ArrowDown"
        ? items[Math.min(index + 1, items.length - 1)]
        : event.key === "ArrowUp"
          ? items[Math.max(index - 1, 0)]
          : event.key === "Home"
            ? items[0]
            : event.key === "End"
              ? items[items.length - 1]
              : null;
    if (!target) return;
    event.preventDefault();
    target.focus();
  }

  return (
    <div ref={rootRef} className="relative inline-flex">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => setOpen((shown) => !shown)}
        onKeyDown={(event) => {
          if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            setOpen(true);
          }
        }}
        className={clsx(CONTROL, "justify-between pr-2.5", open && "bg-pressed", className)}
      >
        <span className={clsx("min-w-0 flex-1 truncate text-left", !current && "text-ink-muted")}>
          {current?.label ?? value ?? placeholder}
        </span>
        {current?.meta && <span className="text-xs tabular-nums text-ink-muted">{current.meta}</span>}
        <ChevronDown className="size-3.5 shrink-0 text-ink-muted" />
      </button>
      {open && (
        <div
          ref={listRef}
          role="listbox"
          aria-label={ariaLabel}
          onKeyDown={onListKeyDown}
          className={clsx(
            MENU,
            "absolute top-full mt-1.5 max-h-80 min-w-full overflow-y-auto",
            align === "right" ? "right-0" : "left-0",
          )}
        >
          {options.map((option) => {
            const selected = option.value === value;
            return (
              <button
                key={option.value}
                type="button"
                role="option"
                aria-selected={selected}
                tabIndex={-1}
                onClick={() => {
                  close();
                  if (!selected) onChange(option.value);
                }}
                className={clsx(MENU_ITEM, selected ? "font-medium text-ink" : "text-ink-secondary")}
              >
                <span className="min-w-0 flex-1 truncate">{option.label}</span>
                {option.meta && <span className="text-xs font-normal text-ink-muted">{option.meta}</span>}
                <Check className={clsx("size-3.5 text-primary", !selected && "invisible")} />
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
