import type { ReactNode } from "react";
import { Boxes, CalendarClock, Hash, Loader2 } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Inputs, Status, VariableValue } from "@/api/types";
import { useComputing, useModel, useValue } from "@/hooks/queries";
import { formatCount } from "@/lib/format";
import { APP } from "@/lib/messages";
import { useVariable } from "@/store/useBoardStore";

/**
 * 화면 맨 아래의 상태 줄입니다. 왼쪽에는 연 모델과 계산의 상태를, 오른쪽에는 고른 변수를 적습니다.
 *
 * 좁은 화면에는 왼쪽만 보입니다.
 */
export function StatusBar() {
  const t = useMessages(APP);
  return (
    <footer
      aria-label={t.statusBar}
      className={cn(
        "flex h-[22px] shrink-0 justify-between border-t border-border bg-background",
        "text-meta text-muted-foreground",
      )}
    >
      <div className="flex min-w-0 max-md:overflow-hidden">
        <ModelItems />
        <ComputeStatus />
      </div>
      <div className="flex min-w-0 max-md:hidden">
        <SelectionItems />
      </div>
    </footer>
  );
}

function Item({ title, className, children }: { title?: string; className?: string; children: ReactNode }) {
  return (
    <div
      title={title}
      className={cn("flex min-w-0 items-center gap-1.5 whitespace-nowrap px-2.5 max-md:shrink-0", className)}
    >
      {children}
    </div>
  );
}

/** 연 모델과, 마지막으로 계산한 실행 입력입니다. */
function ModelItems() {
  const t = useMessages(APP);
  const { data: model } = useModel();
  if (!model) return null;
  return (
    <>
      <Item title={t.modelFolder(model.folder)}>
        <Boxes className="size-3.5 opacity-70" />
        <span className="truncate">{model.package}</span>
      </Item>
      <Item title={model.version ? undefined : t.noVersion}>
        {t.modelVersion} {model.version ?? t.none}
      </Item>
      {model.product && (
        <Item title={t.productHint}>
          {t.product} {model.product}
        </Item>
      )}
      {model.computed ? (
        <ComputedInputs inputs={model.computed} />
      ) : (
        <Item title={t.notComputedHint}>{t.notComputed}</Item>
      )}
    </>
  );
}

function ComputedInputs({ inputs }: { inputs: Inputs }) {
  const t = useMessages(APP);
  const { valuation_year: year, valuation_month: month, run_id: run } = inputs;
  return (
    <>
      {year !== null && (
        <Item title={t.valuation}>
          <CalendarClock className="size-3.5 opacity-70" />
          {year}-{String(month ?? 1).padStart(2, "0")}
        </Item>
      )}
      {run !== null && <Item>run_id {run}</Item>}
      <Item title={t.computedPolicy}>policy_id {inputs.policy_id ?? 0}</Item>
      <Item title={t.computedScenario}>scenario_id {inputs.scenario_id ?? 0}</Item>
    </>
  );
}

const LEVELS: Record<Status["level"], string> = {
  success: "[&>:first-child]:text-success",
  warning: "text-warning",
  error: "text-destructive",
  info: "",
};

function ComputeStatus() {
  const t = useMessages(APP);
  const status = useModel().data?.status;
  if (useComputing()) {
    return (
      <Item>
        <Loader2 className="size-3.5 animate-spin" />
        {t.computing}
      </Item>
    );
  }
  if (!status) return null;
  return (
    <Item title={status.detail ?? status.title} className={LEVELS[status.level]}>
      <span className="size-2 shrink-0 rounded-full bg-current" />
      <span className="truncate">{status.title}</span>
    </Item>
  );
}

/** 고른 변수와 그 값의 크기, 모델의 변수 수입니다. */
function SelectionItems() {
  const t = useMessages(APP);
  const variable = useVariable();
  const { data: value } = useValue(variable);
  const { data: model } = useModel();
  return (
    <>
      {variable && (
        <Item title={variable}>
          <span className="max-w-[22rem] truncate">{variable}</span>
        </Item>
      )}
      {value && (
        <Item>
          <ValueSize value={value} />
        </Item>
      )}
      {model && (
        <Item title={t.variableCount}>
          <Hash className="size-3.5 opacity-70" />
          {formatCount(model.variable_count)}
        </Item>
      )}
    </>
  );
}

function ValueSize({ value }: { value: VariableValue }) {
  const t = useMessages(APP);
  if (value.kind === "scalar") return value.dtype;
  if (value.kind === "timeseries") return t.pointCount(formatCount(value.x.length));
  const { rows, total } = value.table;
  if (rows.length < total) return t.shownRows(formatCount(rows.length), formatCount(total));
  return t.rowCount(formatCount(total));
}
