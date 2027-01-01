import type { ButtonHTMLAttributes, ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";
import { Tooltip } from "./tooltip";

interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label" | "title"> {
  /** 버튼이 하는 일입니다. 툴팁과 화면 낭독기가 읽습니다. */
  label: string;
  /** 아이콘 옆에 적는 글자입니다. */
  text?: string;
  /** 켜고 끄는 버튼의 상태입니다. */
  pressed?: boolean;
  /** `sm` 은 패널 머리의 버튼이고, `lg` 는 상단 막대의 버튼입니다. */
  size?: "sm" | "lg";
  children: ReactNode;
}

/** 바탕 없는 아이콘 버튼입니다. */
export function IconButton({
  label,
  text,
  pressed,
  size = "sm",
  className,
  children,
  ...props
}: IconButtonProps) {
  return (
    <Tooltip content={label}>
      <button
        type="button"
        aria-label={label}
        aria-pressed={pressed}
        className={cn(
          "inline-flex shrink-0 items-center justify-center gap-1 text-muted-foreground transition-colors",
          "hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-40",
          size === "sm" ? "h-6 min-w-6 rounded [&>svg]:size-4" : "h-8 min-w-8 rounded-lg [&>svg]:size-[18px]",
          text && "px-1 text-[11px]",
          pressed && "bg-accent text-foreground",
          className,
        )}
        {...props}
      >
        {children}
        {text}
      </button>
    </Tooltip>
  );
}
