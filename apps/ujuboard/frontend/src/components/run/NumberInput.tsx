import { ChevronDown, ChevronUp } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { Input } from "@/components/ui/input";

/** 정수를 입력하는 칸입니다. 비우면 null 입니다. 오른쪽 버튼으로 1 씩 바꿉니다. */
export function NumberInput({
  value,
  onChange,
  min = -Infinity,
  placeholder,
}: {
  value: number | null;
  onChange: (value: number | null) => void;
  min?: number;
  placeholder?: string;
}) {
  const step = (delta: number) => onChange(Math.max(min, (value ?? 0) + delta));
  // 키보드로는 입력칸에서 화살표 키로 바꿉니다. 그래서 버튼은 포커스를 받지 않습니다.
  const stepButton = { type: "button", tabIndex: -1, "aria-hidden": true } as const;
  return (
    <div className="flex">
      <Input
        type="number"
        className="rounded-r-none [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none"
        value={value ?? ""}
        placeholder={placeholder}
        onChange={({ target }) => onChange(target.value === "" ? null : Math.trunc(target.valueAsNumber))}
      />
      <div
        className={cn(
          "flex flex-col",
          "[&>button]:h-4 [&>button]:border [&>button]:border-l-0 [&>button]:border-input [&>button]:px-1.5",
        )}
      >
        <button {...stepButton} className="rounded-tr-lg bg-secondary hover:bg-accent" onClick={() => step(1)}>
          <ChevronUp className="size-3" />
        </button>
        <button
          {...stepButton}
          className="rounded-br-lg !border-t-0 bg-secondary hover:bg-accent"
          onClick={() => step(-1)}
        >
          <ChevronDown className="size-3" />
        </button>
      </div>
    </div>
  );
}
