import { ChevronDown, ChevronUp } from "lucide-react";
import { cx } from "@uju/board-ui";

/** 입력칸과 버튼을 함께 두르는 윤곽과 포커스 고리입니다. */
const FRAME = cx(
  "flex h-8 overflow-hidden rounded-md bg-surface shadow-control",
  "focus-within:outline-2 focus-within:outline-primary",
);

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
  const stepButton = {
    type: "button",
    tabIndex: -1,
    "aria-hidden": true,
    className: "grid flex-1 place-items-center px-1.5 text-ink-muted hover:bg-tray hover:text-ink",
  } as const;
  return (
    // 입력칸과 버튼이 한 컨트롤로 보이도록 윤곽과 포커스 고리를 바깥에 그립니다.
    <div className={FRAME}>
      <input
        type="number"
        className={[
          "min-w-0 flex-1 bg-transparent px-2.5 text-sm outline-none placeholder:text-ink-muted",
          "[appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none",
        ].join(" ")}
        value={value ?? ""}
        placeholder={placeholder}
        onChange={({ target }) => onChange(target.value === "" ? null : Math.trunc(target.valueAsNumber))}
      />
      <div className="flex flex-col border-l">
        <button {...stepButton} onClick={() => step(1)}>
          <ChevronUp className="size-3" />
        </button>
        <button {...stepButton} onClick={() => step(-1)}>
          <ChevronDown className="size-3" />
        </button>
      </div>
    </div>
  );
}
