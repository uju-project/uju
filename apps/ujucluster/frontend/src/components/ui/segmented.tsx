import { cn } from "@uju/board-ui/cn";

interface SegmentedProps<T extends string> {
  label: string;
  value: T;
  options: readonly { value: T; label: string }[];
  size?: "sm" | "xs";
  disabled?: boolean;
  onChange: (value: T) => void;
}

/** 여럿 가운데 하나를 고르는 버튼의 묶음입니다. */
export function Segmented<T extends string>(props: SegmentedProps<T>) {
  const { label, value: chosen, options, size = "sm", disabled, onChange } = props;
  return (
    <div className="inline-flex rounded-lg bg-accent/70 p-0.5" role="group" aria-label={label}>
      {options.map(({ value, label }) => (
        <button
          key={value}
          type="button"
          aria-pressed={value === chosen}
          disabled={disabled}
          className={cn(
            "rounded-md font-medium transition-colors disabled:opacity-50",
            size === "sm" ? "px-3 py-1.5 text-[13px] leading-5" : "px-2.5 py-1 text-[12px] leading-4",
            value === chosen ? "bg-card shadow-sm" : "text-muted-foreground hover:text-foreground",
          )}
          onClick={() => value !== chosen && onChange(value)}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
