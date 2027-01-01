import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { type Column, isNumeric } from "./cells";
import { TABLE } from "./messages";

/** 열 하나의 필터입니다. Esc 를 누르면 비웁니다. */
export function FilterInput({
  column,
  value,
  onChange,
}: {
  column: Column;
  value: string;
  onChange: (condition: string) => void;
}) {
  const t = useMessages(TABLE);
  return (
    <div className="h-full p-0.5">
      <input
        value={value}
        placeholder={isNumeric(column) ? "1..5, >=3" : t.contains}
        aria-label={t.filterOf(column.name)}
        className={cn(
          "size-full rounded-sm border border-input bg-background px-1 text-meta outline-none",
          "placeholder:text-muted-foreground/70 focus:border-ring",
          value.trim() && "border-primary/60",
          isNumeric(column) && "text-right",
        )}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => event.key === "Escape" && onChange("")}
      />
    </div>
  );
}
