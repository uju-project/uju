import type { ComponentProps } from "react";
import { cn } from "@uju/board-ui/cn";

const VARIANTS = {
  primary: "bg-primary text-primary-foreground hover:bg-primary/90",
  outline: "border border-border bg-card hover:bg-accent",
  ghost: "hover:bg-accent",
  destructive: "bg-destructive text-destructive-foreground hover:bg-destructive/90",
};
const SIZES = { sm: "h-9 rounded-lg px-3.5 text-ui", xs: "h-7 rounded-md px-2.5 text-meta" };

interface ButtonProps extends ComponentProps<"button"> {
  variant?: keyof typeof VARIANTS;
  size?: keyof typeof SIZES;
}

/** 글자가 있는 버튼입니다. 아이콘만 있는 버튼은 `IconButton` 입니다. */
export function Button({ variant = "primary", size = "sm", className, ...props }: ButtonProps) {
  return (
    <button
      type="button"
      className={cn(
        "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap font-medium transition-colors",
        "disabled:pointer-events-none disabled:opacity-50 [&>svg]:h-4 [&>svg]:w-4",
        VARIANTS[variant],
        SIZES[size],
        className,
      )}
      {...props}
    />
  );
}

interface IconButtonProps extends ComponentProps<"button"> {
  /** 스크린 리더가 읽는 이름입니다. `title` 이 없으면 툴팁으로도 씁니다. */
  label: string;
}

/** 아이콘만 있는 버튼입니다. */
export function IconButton({ label, title = label, className, ...props }: IconButtonProps) {
  return (
    <button
      type="button"
      aria-label={label}
      title={title}
      className={cn(
        "inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-muted-foreground",
        "[&>svg]:h-4 [&>svg]:w-4",
        "hover:bg-accent hover:text-foreground disabled:pointer-events-none disabled:opacity-30",
        className,
      )}
      {...props}
    />
  );
}
