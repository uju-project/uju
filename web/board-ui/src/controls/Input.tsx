import type { ComponentProps } from "react";
import clsx from "clsx";
import { INPUT } from "./styles";

/** 한 줄 입력칸입니다. 놓인 칸의 폭을 채웁니다. */
export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={clsx(INPUT, "w-full", className)} {...props} />;
}

/** 여러 줄 입력칸입니다. */
export function Textarea({ className, ...props }: ComponentProps<"textarea">) {
  return <textarea className={clsx(INPUT, "h-auto min-h-[4.5rem] w-full py-2", className)} {...props} />;
}
