// 브라우저 저장소(localStorage)의 값을 읽고 씁니다. 저장소를 쓸 수 없는 브라우저에서는 오류 없이 이번 방문에만
// 유지합니다.

/** 저장한 글입니다. 없거나 저장소를 쓸 수 없으면 `null` 입니다. */
export function readText(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** 글을 저장합니다. `null` 이면 지웁니다. */
export function writeText(key: string, text: string | null) {
  try {
    if (text === null) localStorage.removeItem(key);
    else localStorage.setItem(key, text);
  } catch {
    // 저장소가 가득 찼거나 쓸 수 없습니다.
  }
}

/** JSON 으로 저장한 값입니다. 없거나 읽지 못하면 `fallback` 입니다. 값의 모양은 확인하지 않습니다. */
export function readJson<T>(key: string, fallback: T): T {
  const text = readText(key);
  try {
    return text === null ? fallback : (JSON.parse(text) as T);
  } catch {
    return fallback;
  }
}

export function writeJson(key: string, value: unknown) {
  writeText(key, JSON.stringify(value));
}
