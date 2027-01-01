import { type ComponentProps, type ReactNode, useId } from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@uju/board-ui/cn";

/** 입력칸과 선택 상자의 모양입니다. */
const FIELD = cn(
  "h-9 w-full rounded-lg border border-input bg-card px-3 py-1 text-ui transition-[border-color,box-shadow]",
  "placeholder:text-muted-foreground/75 disabled:cursor-not-allowed disabled:opacity-50",
  "focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/20",
);

export function Input({ className, ...props }: ComponentProps<"input">) {
  return <input className={cn(FIELD, className)} {...props} />;
}

/** 선택 상자입니다. 화살표는 운영체제마다 달라 직접 그립니다. `className` 은 바깥 요소의 폭과 높이를 정합니다. */
export function Select({ className, ...props }: ComponentProps<"select">) {
  return (
    <span className={cn("relative inline-flex h-9 w-full", className)}>
      <select className={cn(FIELD, "peer h-full cursor-pointer appearance-none pr-8")} {...props} />
      <ChevronDown
        aria-hidden
        className={cn(
          "pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground",
          "peer-disabled:opacity-50",
        )}
      />
    </span>
  );
}

interface FieldProps {
  label: string;
  hint?: string;
  /** 있으면 `hint` 대신 보입니다. */
  error?: string;
  /** 입력칸을 그립니다. 받은 `id` 를 입력칸에 주면 이름을 눌러도 포커스가 옮겨 갑니다. */
  children: (id: string) => ReactNode;
}

/** 폼의 한 항목입니다. 위에서부터 이름, 입력칸, 설명입니다. */
export function Field({ label, hint, error, children }: FieldProps) {
  const id = useId();
  const note = error ?? hint;
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <label htmlFor={id} className="text-ui font-medium">
        {label}
      </label>
      {children(id)}
      {note && <span className={cn("text-meta", error ? "text-destructive" : "text-muted-foreground")}>{note}</span>}
    </div>
  );
}
