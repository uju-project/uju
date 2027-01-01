import type { ButtonHTMLAttributes, ReactNode } from "react";
import clsx from "clsx";
import { CONTROL, ICON_BUTTON } from "./styles";

/** 면의 색과 좌우 여백을 뺀, 버튼이 함께 쓰는 모양입니다. */
const BASE = clsx(
  "inline-flex h-8 items-center justify-center gap-2 whitespace-nowrap rounded-md text-sm font-medium",
  "transition-colors disabled:pointer-events-none disabled:opacity-50",
);

const VARIANT = {
  /** 흰 면의 보통 버튼입니다. */
  default: clsx(CONTROL, "justify-center font-medium"),
  /** 그 화면의 주요 동작 하나에만 씁니다. */
  primary: clsx(BASE, "bg-primary px-3 text-on-primary hover:bg-primary/90"),
  /** 되돌릴 수 없는 동작입니다. */
  danger: clsx(BASE, "bg-surface px-3 text-danger shadow-control hover:bg-danger/10"),
  /** 면이 없는 조용한 버튼입니다(줄 안의 동작, 아이콘 버튼). */
  ghost: clsx(BASE, "px-2.5 text-ink-secondary hover:bg-tray hover:text-ink"),
} as const;

/**
 * 버튼입니다. 아이콘은 글자 앞에 16px 로 둡니다. `icon` 만 주고 글자가 없으면 정사각형 아이콘 버튼이고, 이때는
 * `aria-label` 을 줍니다.
 */
export function Button({
  variant = "default",
  icon,
  className,
  children,
  type = "button",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: keyof typeof VARIANT; icon?: ReactNode }) {
  return (
    <button
      type={type}
      className={clsx(VARIANT[variant], "[&>svg]:size-4 [&>svg]:shrink-0", children == null && "w-8 px-0", className)}
      {...rest}
    >
      {icon}
      {children}
    </button>
  );
}

/** 글자 없이 아이콘만 있는 버튼입니다. `label` 은 화면 낭독기가 읽는 이름이고, `title` 을 주지 않으면 툴팁으로도 씁니다. */
export function IconButton({
  label,
  title = label,
  className,
  type = "button",
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return <button type={type} aria-label={label} title={title} className={clsx(ICON_BUTTON, className)} {...rest} />;
}
