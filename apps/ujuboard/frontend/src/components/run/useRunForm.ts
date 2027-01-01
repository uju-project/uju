import { useRef, useState } from "react";
import type { Inputs } from "@/api/types";
import { useSaveInputs } from "@/hooks/queries";

/** 마지막으로 고친 뒤 저장할 때까지 기다리는 시간(ms)입니다. */
const SAVE_DELAY_MS = 400;

/**
 * 실행 탭의 입력입니다. 고친 값은 잠시 뒤 서버가 이 PC 에 기억합니다.
 *
 * 실행 탭을 닫아도 기다리던 저장은 보냅니다. 서버가 입력을 함께 바꾸는 요청(「계산」, 「되돌리기」)을 보내기 전에는
 * `cancelSave` 를 부릅니다.
 */
export function useRunForm(saved: Inputs) {
  const [inputs, setInputs] = useState(saved);
  const { mutate: save } = useSaveInputs();
  const timer = useRef<number>(undefined);

  const cancelSave = () => window.clearTimeout(timer.current);
  const change = (changed: Partial<Inputs>) => {
    const next = { ...inputs, ...changed };
    setInputs(next);
    cancelSave();
    timer.current = window.setTimeout(() => save(next), SAVE_DELAY_MS);
  };
  return { inputs, change, cancelSave };
}

/** 두 입력으로 계산한 값이 같은지입니다. 계약 폴더는 파일을 고르는 데만 쓰므로 비교하지 않습니다. */
export function sameInputs(left: Inputs, right: Inputs): boolean {
  return JSON.stringify(compared(left)) === JSON.stringify(compared(right));
}

/** 서버가 같게 읽는 입력을 같은 값으로 적습니다. 서버는 빈 줄과 앞뒤 빈칸을 버리고, 빈 번호를 0 으로 읽습니다. */
function compared({ policy_dir: _, ...inputs }: Inputs) {
  return {
    ...inputs,
    global_table_name: inputs.global_table_name?.trim() || null,
    table_dirs: inputs.table_dirs?.map((line) => line.trim()).filter(Boolean) ?? [],
    policy_id: inputs.policy_id ?? 0,
    scenario_id: inputs.scenario_id ?? 0,
    compute_vars: inputs.compute_vars ?? [],
  };
}
