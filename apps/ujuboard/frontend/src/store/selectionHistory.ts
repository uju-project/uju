// 변수를 고른 기록입니다. 브라우저의 방문 기록처럼 뒤와 앞으로 갑니다.

export interface SelectionHistory {
  entries: string[];
  /** 지금 고른 변수의 위치입니다. 고른 변수가 없으면 -1 입니다. */
  index: number;
}

/** 기록에 남기는 변수의 최대 수입니다. 넘으면 오래된 변수부터 버립니다. */
const MAX_ENTRIES = 200;

export const EMPTY_HISTORY: SelectionHistory = { entries: [], index: -1 };

export function currentSelection({ entries, index }: SelectionHistory): string | null {
  return entries[index] ?? null;
}

/** 새로 고른 변수를 지금 위치의 다음에 둡니다. 그 뒤의 기록은 버립니다. */
export function pushSelection(history: SelectionHistory, name: string): SelectionHistory {
  if (currentSelection(history) === name) return history;
  const entries = [...history.entries.slice(0, history.index + 1), name].slice(-MAX_ENTRIES);
  return { entries, index: entries.length - 1 };
}

/** `delta` 만큼 뒤(-1)나 앞(+1)으로 갑니다. 기록의 끝을 넘으면 그대로 둡니다. */
export function stepHistory(history: SelectionHistory, delta: number): SelectionHistory {
  const index = history.index + delta;
  return index in history.entries ? { ...history, index } : history;
}

/** `names` 에 없는 변수를 뺍니다. 지금 변수가 빠지면 고른 변수가 없어집니다. */
export function pruneHistory(history: SelectionHistory, names: Set<string>): SelectionHistory {
  const kept = history.entries.map((name, i) => ({ name, i })).filter(({ name }) => names.has(name));
  return { entries: kept.map(({ name }) => name), index: kept.findIndex(({ i }) => i === history.index) };
}
