import type { ComponentProps } from "react";
import { Select } from "@/components/ui/field";
import { PRIORITIES, type Priority, priorityLabel } from "@/lib/jobs";

interface PrioritySelectProps extends Omit<ComponentProps<"select">, "value" | "onChange"> {
  value: Priority;
  onChange: (priority: Priority) => void;
}

export function PrioritySelect({ value, onChange, ...props }: PrioritySelectProps) {
  return (
    <Select value={value} onChange={(event) => onChange(event.target.value as Priority)} {...props}>
      {PRIORITIES.map((priority) => (
        <option key={priority} value={priority}>
          {priorityLabel(priority)}
        </option>
      ))}
    </Select>
  );
}
