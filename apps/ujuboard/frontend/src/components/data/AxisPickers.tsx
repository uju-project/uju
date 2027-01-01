import { CONTROL_LABEL, useMessages } from "@uju/board-ui";
import type { Axis } from "@/api/types";
import { Combobox } from "@/components/ui/combobox";
import { APP } from "@/lib/messages";
import { useBoardStore } from "@/store/useBoardStore";

const ALL = "all";

/** 배열의 축마다 볼 번호를 고릅니다. 고르지 않은 축은 전부 보입니다. */
export function AxisPickers({ axes }: { axes: Axis[] }) {
  const t = useMessages(APP);
  const pickIndex = useBoardStore((state) => state.pickIndex);
  return (
    <div className="flex shrink-0 items-center gap-2 px-4 pb-2">
      <span className={CONTROL_LABEL}>{t.dimension}</span>
      <div className="flex min-w-0 flex-wrap gap-2">
        {axes.map(({ size, index }, axis) => (
          <Combobox
            key={axis}
            className="w-44"
            value={String(index ?? ALL)}
            options={[
              { value: ALL, name: t.wholeAxis(axis) },
              ...Array.from({ length: size }, (_, i) => ({ value: String(i), name: `dim_${axis} = ${i}` })),
            ]}
            onChange={(value) => pickIndex(axis, value === ALL ? null : Number(value))}
          />
        ))}
      </div>
    </div>
  );
}
