import { SelectMenu, useMessages } from "@uju/board-ui";
import { PRIORITIES, type Priority, priorityLabel } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";

interface PrioritySelectProps {
  value: Priority;
  onChange: (priority: Priority) => void;
  disabled?: boolean;
  /** 버튼의 폭입니다. */
  className?: string;
}

export function PrioritySelect({ value, onChange, disabled, className }: PrioritySelectProps) {
  const t = useMessages(COMMON);
  return (
    <SelectMenu
      ariaLabel={t.priority}
      className={className}
      disabled={disabled}
      value={value}
      options={PRIORITIES.map((priority) => ({ value: priority, label: priorityLabel(priority) }))}
      onChange={onChange}
    />
  );
}
