import { AlertTriangle, Check, Copy, Loader2 } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import type { Cell, VariableValue } from "@/api/types";
import { IconButton } from "@/components/ui/icon-button";
import { useModel, useValue } from "@/hooks/queries";
import { useCopy } from "@/hooks/useCopy";
import { tsv } from "@/lib/clipboard";
import { APP } from "@/lib/messages";
import { useBoardStore, useVariable } from "@/store/useBoardStore";

const ICONS = { idle: Copy, pending: Loader2, success: Check, error: AlertTriangle };

type TableValue = Exclude<VariableValue, { kind: "scalar" }>;

/** 보고 있는 표를 전부 복사합니다. 화면이 앞의 행만 받았으면 전체를 다시 받습니다. */
export function CopyTableButton() {
  const { data: value } = useValue(useVariable());
  return value && value.kind !== "scalar" ? <CopyButton value={value} /> : null;
}

function CopyButton({ value }: { value: TableValue }) {
  const t = useMessages(APP);
  const variable = useVariable();
  const field = useBoardStore((state) => state.field);
  const picked = useBoardStore((state) => state.picked);
  const { data: model } = useModel();

  const wholeValue = () => api.value(variable!, field, picked, model!.computed_id, true) as Promise<TableValue>;
  const { copy, status } = useCopy(async () => {
    const whole = value.table.rows.length < value.table.total ? await wholeValue() : value;
    return tsv(copiedRows(whole, [t.field, t.value]));
  });

  const Icon = ICONS[status];
  return (
    <IconButton
      label={status === "success" ? t.copied : status === "error" ? t.copyFailed : t.copyTable}
      disabled={status === "pending"}
      className={status === "error" ? "text-destructive" : undefined}
      onClick={copy}
    >
      <Icon className={status === "pending" ? "animate-spin" : undefined} />
    </IconButton>
  );
}

/** 화면에 보이는 모양 그대로의 행입니다. 첫 행은 열 이름입니다. */
function copiedRows(value: TableValue, fieldHeader: Cell[]): Cell[][] {
  const { columns, rows } = value.table;
  if (value.kind === "table" && value.transpose) {
    return [fieldHeader, ...columns.map(({ name }, i) => [name, rows[0][i]])];
  }
  return [columns.map(({ name }) => name), ...rows];
}
