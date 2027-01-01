import type { ComponentProps } from "react";
import { cn } from "@uju/board-ui/cn";

/** 입력칸, 여러 줄 입력칸, 선택 상자가 함께 쓰는 모양입니다. */
export const fieldClass = [
  "flex h-8 w-full items-center rounded-lg border border-input bg-secondary px-2.5 py-1 text-ui text-foreground",
  "transition-colors placeholder:text-muted-foreground focus-visible:border-ring focus-visible:outline-none",
].join(" ");

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(fieldClass, className)} {...props} />;
}

export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={cn(fieldClass, "h-auto min-h-[4.5rem]", className)} {...props} />;
}
