import type { ComponentProps } from "react";
import { cn } from "@uju/board-ui/cn";

const VARIANTS = {
  primary: "bg-primary text-primary-foreground hover:bg-primary/90",
  outline: "border border-input hover:bg-accent",
  ghost: "hover:bg-accent",
  destructive: "bg-destructive text-destructive-foreground hover:bg-destructive/90",
};
const SIZES = { sm: "h-8 rounded-lg px-3", xs: "h-7 rounded-md px-2" };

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
        "inline-flex items-center justify-center gap-1.5 whitespace-nowrap text-xs font-medium transition-colors",
        "disabled:pointer-events-none disabled:opacity-50",
        VARIANTS[variant],
        SIZES[size],
        className,
      )}
      {...props}
    />
  );
}
