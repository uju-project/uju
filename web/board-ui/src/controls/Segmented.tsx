import { useRef } from "react";
import type { KeyboardEvent, ReactNode } from "react";
import clsx from "clsx";
import { CONTROL_LABEL } from "./styles";

export interface SegmentedOption<T extends string> {
  value: T;
  label: string;
  /** 이름 앞에 두는 아이콘입니다. */
  icon?: ReactNode;
  /** 이름이 화면 언어와 다른 언어일 때 그 언어입니다(언어 고르기의 「English」). */
  lang?: string;
}

/**
 * 몇 개 가운데 하나를 고르는 세그먼트(라디오) 컨트롤입니다.
 *
 * 라디오 그룹의 키보드 관례를 따릅니다. Tab 은 그룹에 한 번만 멈추고, 화살표 키가 선택을 옮기며 포커스도 따라갑니다.
 * `label` 은 컨트롤 앞에 적는 이름이고, 이름을 적지 않는 곳은 `ariaLabel` 을 줍니다.
 *
 * `manual` 이면 화살표 키는 포커스만 옮기고, Enter 나 Space 로 고릅니다. 고르는 즉시 서버의 상태를 바꾸는 곳에 씁니다.
 */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  label,
  ariaLabel,
  disabled = false,
  manual = false,
  title,
}: {
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  label?: string;
  ariaLabel?: string;
  disabled?: boolean;
  manual?: boolean;
  title?: string;
}) {
  const group = useRef<HTMLDivElement>(null);

  function onKeyDown(event: KeyboardEvent) {
    if (disabled) return;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const buttons = [...(group.current?.querySelectorAll<HTMLElement>('[role="radio"]') ?? [])];
    const focused = buttons.indexOf(document.activeElement as HTMLElement);
    const index = focused >= 0 ? focused : options.findIndex((option) => option.value === value);
    const next = (index + step + options.length) % options.length;
    if (manual) {
      buttons[next]?.focus();
      return;
    }
    onChange(options[next].value);
    // 다시 그린 뒤에 새로 고른 칸으로 포커스를 옮깁니다.
    requestAnimationFrame(() => group.current?.querySelector<HTMLElement>('[aria-checked="true"]')?.focus());
  }

  return (
    <div className={clsx("flex items-center gap-2", disabled && "opacity-45")} title={title}>
      {label && <span className={CONTROL_LABEL}>{label}</span>}
      <div
        ref={group}
        role="radiogroup"
        aria-label={ariaLabel ?? label}
        aria-disabled={disabled || undefined}
        onKeyDown={onKeyDown}
        className="inline-flex rounded-md bg-tray p-0.5"
      >
        {options.map((option) => {
          const checked = value === option.value;
          return (
            <button
              key={option.value}
              type="button"
              role="radio"
              lang={option.lang}
              aria-checked={checked}
              disabled={disabled}
              tabIndex={!disabled && checked ? 0 : -1}
              onClick={() => !checked && onChange(option.value)}
              className={clsx(
                "inline-flex h-7 items-center gap-1.5 whitespace-nowrap rounded-sm px-2.5 text-sm transition-colors",
                "[&>svg]:size-4 [&>svg]:shrink-0",
                disabled && "cursor-default",
                checked
                  ? "bg-surface font-medium text-ink shadow-chip"
                  : clsx("text-ink-muted", !disabled && "hover:text-ink-secondary"),
              )}
            >
              {option.icon}
              {option.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
