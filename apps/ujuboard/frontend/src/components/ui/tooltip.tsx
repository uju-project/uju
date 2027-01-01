import type { ReactNode } from "react";
import * as Radix from "@radix-ui/react-tooltip";
import { cn } from "@uju/board-ui/cn";

export const TooltipProvider = Radix.Provider;

/** 요소 하나(`children`)에 붙이는 설명입니다. */
export function Tooltip({ content, children }: { content: ReactNode; children: ReactNode }) {
  return (
    <Radix.Root>
      <Radix.Trigger asChild>{children}</Radix.Trigger>
      <Radix.Portal>
        <Radix.Content
          sideOffset={4}
          className={cn(
            "z-50 max-w-xs rounded-md border border-border bg-popover px-2.5 py-1.5",
            "text-xs text-foreground shadow-md",
          )}
        >
          {content}
        </Radix.Content>
      </Radix.Portal>
    </Radix.Root>
  );
}
