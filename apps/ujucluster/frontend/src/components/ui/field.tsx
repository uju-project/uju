import { type ReactNode, useId } from "react";
import { cx } from "@uju/board-ui";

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
      <label htmlFor={id} className="text-sm font-medium">
        {label}
      </label>
      {children(id)}
      {note && <span className={cx("text-xs", error ? "text-danger" : "text-ink-muted")}>{note}</span>}
    </div>
  );
}
