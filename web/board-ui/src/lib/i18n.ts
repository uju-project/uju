// 화면 언어(한국어·영어)입니다.
//
// 고른 언어는 브라우저 저장소에 두고, 저장 키는 앱이 정해 initLang 에 넘깁니다. 앱은 화면을 그리기 전에 initLang 을
// 한 번 부릅니다. 고른 언어는 <html> 의 lang 속성에도 적습니다.
//
// 문자열 사전은 쓰는 모듈 옆에 둡니다. 한국어 사전을 원본으로 쓰고 영어 사전은 같은 타입으로 선언합니다. 키가
// 빠지거나 함수 인자가 어긋나면 tsc 가 잡습니다.
//
//   const ko = { refresh: "새로고침", unknown: (path: string) => `모르는 화면입니다: ${path}` };
//   const en: typeof ko = { refresh: "Refresh", unknown: (path) => `Unknown page: ${path}` };
//   const MESSAGES = { ko, en };
//   // 컴포넌트: const t = useMessages(MESSAGES);  순수 함수: const t = pick(MESSAGES);
//
// pick 은 함수 안에서 부릅니다. 모듈을 불러올 때 부르면 앱이 initLang 을 부르기 전의 언어를 읽습니다.
// 서버가 만든 문장(오류 메시지, 상태 설명)은 번역하지 않습니다.
import { useSyncExternalStore } from "react";

export type Lang = "ko" | "en";

export const LANGS: readonly Lang[] = ["ko", "en"];

/** 언어 선택 칸에 적는 이름입니다. 어느 언어로 보든 그 언어의 제 이름으로 적습니다. */
export const LANG_LABELS: Record<Lang, string> = { ko: "한국어", en: "English" };

/** 언어별 사전 묶음입니다. 영어 사전은 한국어 사전과 같은 타입이어야 합니다. */
export type Messages<M> = Record<Lang, M>;

let current: Lang = "en";
let storageKey = "";
const listeners = new Set<() => void>();

/** 저장된 언어를 읽어 적용합니다. 앱이 화면을 그리기 전에 저장 키와 함께 한 번 부릅니다. */
export function initLang(key: string) {
  storageKey = key;
  current = readLang(key);
  document.documentElement.lang = current;
}

/** 저장한 언어입니다. 고른 적이 없으면 브라우저의 언어가 한국어일 때만 한국어이고, 그 밖에는 영어입니다. */
function readLang(key: string): Lang {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(key);
  } catch {
    // 저장소를 막은 브라우저에서는 브라우저의 언어를 따릅니다.
  }
  if (saved === "ko" || saved === "en") return saved;
  return navigator.language.toLowerCase().startsWith("ko") ? "ko" : "en";
}

/** 지금 언어입니다. 컴포넌트에서는 `useLang` 을 씁니다. */
export function currentLang(): Lang {
  return current;
}

/** 언어를 바꾸고 저장합니다. 저장소를 쓸 수 없는 브라우저에서는 이번 방문에만 유지합니다. */
export function setLang(next: Lang) {
  if (next === current) return;
  current = next;
  document.documentElement.lang = next;
  try {
    localStorage.setItem(storageKey, next);
  } catch {
    // 저장하지 못하면 이번 방문에만 유지합니다.
  }
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** 지금 언어입니다. 언어를 바꾸면 이 훅을 쓴 컴포넌트를 다시 그립니다. */
export function useLang(): Lang {
  return useSyncExternalStore(subscribe, currentLang);
}

/** 사전 묶음에서 지금(또는 지정한) 언어의 사전을 고릅니다. 렌더 밖의 순수 함수가 씁니다. */
export function pick<M>(messages: Messages<M>, lang: Lang = current): M {
  return messages[lang];
}

/** 지금 언어의 사전입니다. 언어를 바꾸면 이 훅을 쓴 컴포넌트를 다시 그립니다. */
export function useMessages<M>(messages: Messages<M>): M {
  return messages[useLang()];
}
