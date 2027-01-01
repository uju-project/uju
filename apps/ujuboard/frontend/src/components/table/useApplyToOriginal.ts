import { useMessages } from "@uju/board-ui";
import { isConflict } from "@/api/client";
import type { TableEntry } from "@/api/types";
import { confirm } from "@/components/ui/confirm";
import { useApplyTable } from "@/hooks/queries";
import { TABLE } from "./messages";

/**
 * 고친 표로 원본 파일을 덮어쓰는 「원본에 반영」입니다. 덮어쓰기 전에 사용자에게 묻습니다.
 *
 * 고친 뒤 원본이 바뀌었으면 그 사실도 알립니다. 화면이 아직 모르던 변경은 서버가 거절하므로 한 번 더 묻습니다.
 */
export function useApplyToOriginal() {
  const t = useMessages(TABLE);
  const { mutate, ...result } = useApplyTable();
  const apply = async ({ name, source, stale }: TableEntry) => {
    const question = [t.confirmApply(name), `${t.original}: ${source}`, t.applyExplained];
    if (stale) question.push(t.originalChangedWarning);
    if (!(await confirm({ title: t.apply, text: question.join("\n\n") }))) return;
    const onError = async (error: Error) => {
      if (stale || !isConflict(error)) return;
      const anyway = { title: t.apply, text: `${error.message}\n\n${t.confirmApplyAnyway}` };
      if (await confirm(anyway)) mutate({ name, overwriteChanged: true });
    };
    mutate({ name, overwriteChanged: stale }, { onError });
  };
  return { ...result, apply };
}

/** 고친 표를 원본에 반영할 수 없는 이유입니다. 반영할 수 있으면 null 입니다. */
export function useApplyRefusal({ unsaved, edited, apply_blocked }: TableEntry): string | null {
  const t = useMessages(TABLE);
  if (unsaved) return t.saveBeforeApply;
  return edited ? apply_blocked : t.nothingToApply;
}
