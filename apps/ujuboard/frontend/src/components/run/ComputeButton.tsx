import { useState } from "react";
import { Loader2, Play } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import type { Inputs, Model } from "@/api/types";
import { Button } from "@/components/ui/button";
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
      {advice && !model.problem && !empty && <p className="text-[12px] text-muted-foreground">{advice}</p>}
      <Button
        className="h-9 w-full"
        disabled={computing || empty}
        title={empty ? t.pickComputeVars : undefined}
        onClick={() => (unsaved.length > 0 ? setAsking(true) : compute())}
      >
        {computing ? <Loader2 className="size-4 animate-spin" /> : <Play className="size-4 fill-current" />}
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
    <div role="alertdialog" className="space-y-2 rounded-md border border-warning/40 bg-warning/10 p-2 text-[12px]">
      <p>
        {t.unsavedTables(names.length)}: <span className="font-mono">{names.join(", ")}</span>
      </p>
      <p className="text-meta text-muted-foreground">{t.computeReadsSaved}</p>
      {error && <p className="text-meta text-destructive">{error}</p>}
      <div className="flex flex-wrap gap-1.5">
        <Button size="xs" autoFocus disabled={saving} onClick={onSave}>
          {saving && <Loader2 className="size-3 animate-spin" />}
          {t.saveAndCompute}
        </Button>
        <Button size="xs" variant="outline" disabled={saving} onClick={onCompute}>
          {t.computeSaved}
        </Button>
        <Button size="xs" variant="ghost" disabled={saving} onClick={onCancel}>
          {t.cancel}
        </Button>
      </div>
    </div>
  );
}
