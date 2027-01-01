// 이름과 설명에서 검색어를 찾고 순위를 정합니다.

export interface SearchItem {
  name: string;
  description?: string | null;
}

/** 일치한 글자의 위치입니다. `score` 가 작을수록 앞에 둡니다. */
interface Match {
  positions: number[];
  score: number;
}

/** 검색 결과 하나입니다. 이름과 설명에서 강조할 글자의 위치가 있습니다. */
export interface SearchHit<Item extends SearchItem> {
  item: Item;
  name: number[];
  description: number[];
}

/** 일치하는 방법입니다. 앞에 있는 방법의 결과를 먼저 보입니다. */
const WAYS = ["whole", "start", "inside", "letters", "scattered", "description"] as const;

/** 같은 방법으로 일치했으면 좁게, 그다음은 앞에서 일치한 것을 앞에 둡니다. */
function match(way: (typeof WAYS)[number], positions: number[]): Match {
  const start = positions[0];
  const width = positions[positions.length - 1] - start;
  return { positions, score: WAYS.indexOf(way) * 1e6 + Math.min(width, 999) * 1e3 + Math.min(start, 999) };
}

const range = (start: number, length: number) => Array.from({ length }, (_, i) => start + i);
const isLetter = (letter: string) => /[\p{L}\p{N}]/u.test(letter);

/**
 * 이름이 검색어와 일치하는지 봅니다. 대소문자는 구분하지 않습니다.
 *
 * 이어진 글자를 먼저 찾습니다. 없으면 밑줄과 공백을 빼고 찾고(`pv benefits` 로 `pv_benefits`), 그래도 없으면 순서만 맞는
 * 글자를 찾습니다(`pvbe` 로 `pv_benefits`).
 */
function matchName(query: string, name: string): Match | null {
  const text = name.toLowerCase();
  const at = text.indexOf(query);
  if (at >= 0) return match(text === query ? "whole" : at === 0 ? "start" : "inside", range(at, query.length));

  const letters = range(0, text.length).filter((i) => isLetter(text[i]));
  const compact = letters.map((i) => text[i]).join("");
  const wanted = [...query].filter(isLetter).join("");
  if (!wanted) return null;
  const compactAt = compact.indexOf(wanted);
  if (compactAt >= 0) return match("letters", letters.slice(compactAt, compactAt + wanted.length));

  const positions: number[] = [];
  let from = 0;
  for (const letter of wanted) {
    const found = compact.indexOf(letter, from);
    if (found < 0) return null;
    positions.push(letters[found]);
    from = found + 1;
  }
  return match("scattered", positions);
}

function matchDescription(query: string, description: string): Match | null {
  const at = description.toLowerCase().indexOf(query);
  return at < 0 ? null : match("description", range(at, query.length));
}

/** 검색어와 일치하는 항목을 순위대로 `limit` 개까지 찾습니다. 설명만 일치한 항목은 이름이 일치한 항목 뒤에 둡니다. */
export function searchItems<Item extends SearchItem>(
  items: readonly Item[],
  query: string,
  limit: number,
): SearchHit<Item>[] {
  const wanted = query.trim().toLowerCase();
  if (!wanted) return items.slice(0, limit).map((item) => ({ item, name: [], description: [] }));

  const hits: (SearchHit<Item> & { score: number })[] = [];
  for (const item of items) {
    const name = matchName(wanted, item.name);
    const found = name ?? (item.description ? matchDescription(wanted, item.description) : null);
    if (!found) continue;
    const { positions, score } = found;
    hits.push({ item, name: name ? positions : [], description: name ? [] : positions, score });
  }
  hits.sort((a, b) => a.score - b.score || a.item.name.localeCompare(b.item.name));
  return hits.slice(0, limit);
}
