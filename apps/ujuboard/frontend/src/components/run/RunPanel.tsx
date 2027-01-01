import type { ReactNode } from "react";
import { RotateCcw } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { failureStatus } from "@/api/client";
import type { Model } from "@/api/types";
import { ProblemPanel } from "@/components/ProblemPanel";
import { StatusBox } from "@/components/StatusBox";
import { Input, Textarea } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useModel, useModelError, useResetInputs } from "@/hooks/queries";
import { useBoardStore } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";
import { ComputeButton } from "./ComputeButton";
import { ComputeVarsPicker } from "./ComputeVarsPicker";
import { RUN } from "./messages";
import { NumberInput } from "./NumberInput";
import { PolicyFilePicker } from "./PolicyFilePicker";
import { sameInputs, useRunForm } from "./useRunForm";
import { ViewFileButtons } from "./ViewFileButtons";

/** 사이드바의 실행 탭입니다. 실행 입력을 고치고 계산합니다. */
export function RunPanel() {
  const { data: model } = useModel();
  // 서버가 입력을 바꾸면 입력칸을 새 값으로 다시 만듭니다.
  const revision = useBoardStore((state) => state.inputsRevision);
  return model ? <RunForm key={revision} model={model} /> : null;
}

const MONTHS = Array.from({ length: 12 }, (_, i) => String(i + 1));

function RunForm({ model }: { model: Model }) {
  const t = useMessages(RUN);
  const { inputs, change, cancelSave } = useRunForm(model.inputs);
  const failure = useModelError();
  const status = failure ? failureStatus(failure) : model.status;

  const number = (name: NumberName, min?: number) => (
    <Field label={name}>
      <NumberInput
        value={inputs[name]}
        min={min}
        placeholder={min === undefined ? t.unset : String(min)}
        onChange={(value) => change({ [name]: value })}
      />
    </Field>
  );

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="ide-panel-header justify-between gap-2 px-3">
        <div className="panel-title">{t.title}</div>
        {model.defaults_from && !sameInputs(inputs, model.defaults) && (
          <ResetButton source={model.defaults_from} onReset={cancelSave} />
        )}
      </div>
      <div className="flex-1 space-y-3 overflow-y-auto p-3">
        <Field label={t.modelFolder}>
          <Input
            readOnly
            value={model.folder}
            title={model.folder}
            className="text-muted-foreground"
            onFocus={(event) => event.currentTarget.select()}
          />
        </Field>
        <div className="grid grid-cols-2 gap-2">
          {number("valuation_year")}
          <Field label="valuation_month">
            <Select
              value={inputs.valuation_month === null ? null : String(inputs.valuation_month)}
              options={MONTHS}
              placeholder={t.unset}
              onChange={(month) => change({ valuation_month: Number(month) })}
            />
          </Field>
        </div>
        {number("projection_months")}
        <Field label="global_table_name">
          <Input
            value={inputs.global_table_name ?? ""}
            placeholder={t.unset}
            onChange={(event) => change({ global_table_name: event.target.value })}
          />
        </Field>
        {number("run_id")}
        <Field label={t.tableDirs}>
          <Textarea
            value={inputs.table_dirs?.join("\n") ?? ""}
            placeholder={"data/scenarios\ndata/tables"}
            onChange={(event) => change({ table_dirs: event.target.value.split("\n") })}
          />
          <EditedTablesNote edited={model.edited_tables.length} unsaved={model.unsaved_tables.length} />
        </Field>
        <Field label={t.policyDir}>
          <Input
            value={inputs.policy_dir ?? ""}
            placeholder="data/model"
            onChange={(event) => change({ policy_dir: event.target.value })}
          />
        </Field>
        <Field label={t.policyFile}>
          <PolicyFilePicker
            folder={inputs.policy_dir ?? ""}
            value={inputs.policy_filepath}
            onChange={(path) => change({ policy_filepath: path })}
          />
          <Note>{t.policyFileHint}</Note>
        </Field>
        <div className="grid grid-cols-2 gap-2">
          {number("policy_id", 0)}
          {number("scenario_id", 0)}
        </div>
        <Field label={t.computeVars}>
          <ComputeVarsPicker names={inputs.compute_vars ?? []} onChange={(names) => change({ compute_vars: names })} />
        </Field>

        <ComputeButton model={model} inputs={inputs} onCompute={cancelSave} />
        {model.problem && <ProblemPanel problem={model.problem} />}
        <ViewFileButtons />
        {status && <StatusBox status={status} />}
      </div>
    </div>
  );
}

/** 숫자를 입력하는 실행 입력의 이름입니다. */
type NumberName = "valuation_year" | "projection_months" | "run_id" | "policy_id" | "scenario_id";

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div role="group" aria-label={label}>
      <div className="mb-1 text-[12px] text-muted-foreground">{label}</div>
      {children}
    </div>
  );
}

function Note({ children }: { children: ReactNode }) {
  return <p className="mt-1 text-meta text-muted-foreground">{children}</p>;
}

/** 입력을 처음 값으로 되돌립니다. `source` 는 처음 값을 읽은 곳(`uju.toml`)입니다. */
function ResetButton({ source, onReset }: { source: string; onReset: () => void }) {
  const t = useMessages(RUN);
  const reset = useResetInputs();
  return (
    <button
      type="button"
      title={t.resetHint(source)}
      disabled={reset.isPending}
      className={cn(
        "flex items-center gap-1 rounded-sm px-1 text-meta text-muted-foreground hover:bg-accent",
        "hover:text-foreground disabled:opacity-50",
      )}
      onClick={() => {
        onReset();
        reset.mutate();
      }}
    >
      <RotateCcw className="size-3" />
      {t.reset(source)}
    </button>
  );
}

/** 고친 표의 수입니다. 표의 목록은 사이드바의 「표」에 있습니다. */
function EditedTablesNote({ edited, unsaved }: { edited: number; unsaved: number }) {
  const t = useMessages(RUN);
  const openSide = useLayoutStore((state) => state.openSide);
  if (edited + unsaved === 0) return null;
  return (
    <div className="mt-1.5 flex items-center gap-2 text-meta text-muted-foreground">
      <span className="min-w-0 flex-1">
        {edited > 0 && t.editedTables(edited)}{" "}
        {unsaved > 0 && <span className="text-warning">{t.unsavedTables(unsaved)}</span>}
      </span>
      <button type="button" className="shrink-0 text-primary hover:underline" onClick={() => openSide("tables")}>
        {t.showTables}
      </button>
    </div>
  );
}
