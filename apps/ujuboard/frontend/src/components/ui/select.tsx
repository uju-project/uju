import * as Radix from "@radix-ui/react-select";
import { Check, ChevronDown } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { fieldClass } from "./input";

/** 항목이 적은 선택 상자입니다. 항목이 많아 검색해야 하면 `Combobox` 를 씁니다. */
export function Select({
  value,
  onChange,
  options,
  placeholder,
}: {
  value: string | null;
  onChange: (value: string) => void;
  options: string[];
  placeholder: string;
}) {
  return (
    <Radix.Root value={value ?? ""} onValueChange={onChange}>
      <Radix.Trigger className={cn(fieldClass, "justify-between data-[placeholder]:text-muted-foreground")}>
        <Radix.Value placeholder={placeholder} />
        <ChevronDown className="size-4 opacity-60" />
      </Radix.Trigger>
      <Radix.Portal>
        <Radix.Content
          position="popper"
          className={cn(
            "z-50 w-[var(--radix-select-trigger-width)] overflow-hidden rounded-lg border border-border bg-popover",
            "text-foreground shadow-float",
          )}
        >
          <Radix.Viewport className="max-h-72 p-1">
            {options.map((option) => (
              <Radix.Item
                key={option}
                value={option}
                className={cn(
                  "relative flex cursor-pointer select-none items-center rounded-md py-1.5 pl-7 pr-2 text-ui",
                  "outline-none focus:bg-accent",
                )}
              >
                <Radix.ItemIndicator className="absolute left-1.5">
                  <Check className="size-4" />
                </Radix.ItemIndicator>
                <Radix.ItemText>{option}</Radix.ItemText>
              </Radix.Item>
            ))}
          </Radix.Viewport>
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
