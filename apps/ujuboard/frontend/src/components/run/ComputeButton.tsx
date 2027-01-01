import { useState } from "react";
import { Loader2, Play } from "lucide-react";
import { Button, useMessages } from "@uju/board-ui";
import type { Inputs, Model } from "@/api/types";
import { useCompute, useComputing, useSaveTables } from "@/hooks/queries";
import { useBoardStore } from "@/store/useBoardStore";
import { RUN } from "./messages";
import { sameInputs } from "./useRunForm";

/**
 * 「계산」 버튼과, 화면의 값이 지금 입력으로 계산한 값이 아닐 때의 안내입니다.
 *
 * 계산은 저장한 표만 읽습니다. 저장하지 않은 표가 있으면 저장하고 계산할지 먼저 묻습니다.
 */
export function ComputeButton({
  model,
  inputs,
  onCompute,
}: {
  model: Model;
  inputs: Inputs;
  /** 계산 요청을 보내기 전에 부릅니다. */
  onCompute: () => void;
}) {
  const t = useMessages(RUN);
  const { mutate } = useCompute();
  const save = useSaveTables();
  const computing = useComputing();
  const [asking, setAsking] = useState(false);
  const unsaved = model.unsaved_tables;
  const empty = !inputs.compute_vars?.length;
  const advice = useAdvice(model, inputs);

  const compute = () => {
    setAsking(false);
    onCompute();
    mutate(inputs);
  };
  return (
    <>
      {advice && !model.problem && !empty && <p className="text-xs text-ink-muted">{advice}</p>}
      <Button
        variant="primary"
        className="w-full"
        disabled={computing || empty}
        title={empty ? t.pickComputeVars : undefined}
        onClick={() => (unsaved.length > 0 ? setAsking(true) : compute())}
      >
        {computing ? <Loader2 className="animate-spin" /> : <Play className="fill-current" />}
        {computing ? t.computing : t.compute}
      </Button>
      {asking && unsaved.length > 0 && (
        <UnsavedPrompt
          names={unsaved}
          saving={save.isPending}
          error={save.error?.message}
          // 저장하면 저장하지 않은 표가 없어져 이 안내가 먼저 사라집니다. 그래서 저장은 버튼이 맡습니다.
          onSave={() => save.mutate(undefined, { onSuccess: compute })}
          onCompute={compute}
          onCancel={() => setAsking(false)}
        />
      )}
    </>
  );
}

/** 「계산」을 눌러야 하는 이유입니다. 화면의 값이 지금 입력으로 계산한 값이면 null 입니다. */
function useAdvice(model: Model, inputs: Inputs): string | null {
  const t = useMessages(RUN);
  const tablesChanged = useBoardStore((state) => state.tablesChanged);
  if (!model.computed) return t.notComputed;
  if (!sameInputs(inputs, model.computed)) return t.inputsChanged;
  return tablesChanged ? t.tablesChanged : null;
}

function UnsavedPrompt({
  names,
  saving,
  error,
  onSave,
  onCompute,
  onCancel,
}: {
  names: string[];
  saving: boolean;
  error?: string;
  /** 저장하고 계산합니다. */
  onSave: () => void;
  /** 저장하지 않고 계산합니다. */
  onCompute: () => void;
  onCancel: () => void;
}) {
  const t = useMessages(RUN);
  return (
    <div role="alertdialog" className="space-y-2 rounded-lg bg-warning/10 p-3">
      <p>
        {t.unsavedTables(names.length)}: <span className="font-mono">{names.join(", ")}</span>
      </p>
      <p className="text-xs text-ink-muted">{t.computeReadsSaved}</p>
      {error && <p className="text-xs text-danger">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" autoFocus disabled={saving} onClick={onSave}>
          {saving && <Loader2 className="animate-spin" />}
          {t.saveAndCompute}
        </Button>
        <Button disabled={saving} onClick={onCompute}>
          {t.computeSaved}
        </Button>
        <Button variant="ghost" disabled={saving} onClick={onCancel}>
          {t.cancel}
        </Button>
      </div>
    </div>
  );
}
