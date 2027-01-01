import type { ComponentProps, ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";

interface CheckboxProps extends Omit<ComponentProps<"input">, "type" | "onChange"> {
  label?: ReactNode;
  /** 이름 아래에 적는 설명입니다. */
  hint?: ReactNode;
  /** 참이면 일부만 고른 상태로 그립니다. */
  partial?: boolean;
  onChange: (checked: boolean) => void;
}

export function Checkbox({ label, hint, partial = false, onChange, className, ...props }: CheckboxProps) {
  return (
    <label className={cn("inline-flex cursor-pointer gap-2 text-ui", hint ? "items-start" : "items-center", className)}>
      <input
        type="checkbox"
        className={cn("h-4 w-4 shrink-0 accent-[hsl(var(--primary))]", hint && "mt-0.5")}
        ref={(input) => {
          if (input) input.indeterminate = partial;
        }}
        onChange={(event) => onChange(event.target.checked)}
        {...props}
      />
      {(label || hint) && (
        <span className="flex min-w-0 flex-col">
          {label}
          {hint && <span className="text-meta text-muted-foreground">{hint}</span>}
        </span>
      )}
    </label>
  );
}
