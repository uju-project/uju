import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { ApiError, failureStatus } from "@/api/client";
import type { ValueTable } from "@/api/types";
import { ProblemPanel } from "@/components/ProblemPanel";
import { StatusBox } from "@/components/StatusBox";
import { Button } from "@/components/ui/button";
import { useModel, useValue } from "@/hooks/queries";
import { formatCell } from "@/lib/format";
import { APP } from "@/lib/messages";
import { READONLY } from "@/lib/readonly";
import { useVariable } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";
import { AxisPickers } from "./AxisPickers";
import { DataTable } from "./DataTable";
import { TimeSeriesChart } from "./TimeSeriesChart";

/** 고른 변수의 값입니다. 시계열은 차트와 표를, 배열은 표를, 스칼라는 값 하나를 보입니다. */
export function ValueView() {
  const t = useMessages(APP);
  const variable = useVariable();
  const { data: model } = useModel();
  const { data: value, error } = useValue(variable);

  if (!model) return null;
  if (!model.computed) return <NotComputed failed={model.problem !== null} />;
  if (!variable) return <Hint>{t.pickVariableForValue}</Hint>;
  if (error) return <Failure error={error} />;
  if (!value) return <Hint>{t.loading}</Hint>;

  if (value.kind === "scalar") {
    return <div className="p-3 text-[15px] tabular-nums">{formatCell(value.value, value.integer)}</div>;
  }
  if (value.kind === "table" && value.transpose) return <FieldTable table={value.table} />;
  return (
    <div className="flex h-full min-h-0 flex-col">
      {value.axes && <AxisPickers axes={value.axes} />}
      {value.kind === "timeseries" && value.series.length > 0 && (
        <div className="min-h-[180px] flex-[45] px-2 pt-1">
          <TimeSeriesChart x={value.x} series={value.series} />
        </div>
      )}
      <DataTable key={value.name} table={value.table} className="min-h-0 flex-[55]" />
    </div>
  );
}

function Hint({ children }: { children: ReactNode }) {
  return (
    <div
      className={cn(
        "flex h-full flex-col items-center justify-center gap-3 p-6",
        "text-center text-sm text-muted-foreground",
      )}
    >
      {children}
    </div>
  );
}

/** 계산하기 전의 안내입니다. `failed` 는 마지막 「계산」이 실패했는지입니다. */
function NotComputed({ failed }: { failed: boolean }) {
  const t = useMessages(APP);
  const openSide = useLayoutStore((state) => state.openSide);
  return (
    <Hint>
      <div>
        <div className="font-medium text-foreground">{failed ? t.lastComputeFailed : t.notComputedYet}</div>
        <div className="mt-1">{READONLY ? t.computeElsewhere : failed ? t.fixProblem : t.checkInputs}</div>
      </div>
      {!READONLY && (
        <Button variant="outline" onClick={() => openSide("run")}>
          {t.openRunTab}
        </Button>
      )}
    </Hint>
  );
}

function Failure({ error }: { error: Error }) {
  const problem = error instanceof ApiError ? error.reason?.problem : undefined;
  return (
    <div className="h-full space-y-2 overflow-auto p-2">
      <StatusBox status={failureStatus(error)} />
      {problem && <ProblemPanel problem={problem} />}
    </div>
  );
}

/** Record 의 스칼라 필드를 한 줄에 하나씩 보입니다. */
function FieldTable({ table }: { table: ValueTable }) {
  const [row] = table.rows;
  return (
    <div className="h-full overflow-auto text-xs">
      <table className="w-full border-collapse">
        <tbody>
          {table.columns.map(({ name, integer }, i) => (
            <tr key={name} className="border-b border-border/50 even:bg-muted">
              <th className="whitespace-nowrap px-2 py-1 text-left font-semibold text-muted-foreground">{name}</th>
              <td className="px-2 py-1 text-right tabular-nums">{formatCell(row[i], integer)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
