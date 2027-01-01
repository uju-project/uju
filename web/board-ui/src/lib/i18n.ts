// 화면의 언어입니다. 고른 언어는 앱이 정한 키로 브라우저에 저장하고, <html> 의 lang 속성에도 적습니다. 고른 적이 없으면
// 브라우저의 언어를 따릅니다.
//
// 문구의 사전은 쓰는 모듈 옆에 둡니다. 영어 사전을 한국어 사전의 타입으로 선언하므로 키나 인자가 다르면 tsc 가
// 실패합니다.
//
//   const ko = { refresh: "새로고침", unknown: (path: string) => `모르는 화면입니다: ${path}` };
//   const en: typeof ko = { refresh: "Refresh", unknown: (path) => `Unknown page: ${path}` };
//   const MESSAGES = { ko, en };
//
// 컴포넌트는 `useMessages(MESSAGES)`, 다른 함수는 `pick(MESSAGES)` 로 지금 언어의 사전을 읽습니다. `pick` 을 모듈의 맨
// 위에서 부르면 `initLang` 보다 먼저 실행되어 언어가 맞지 않습니다. 서버가 보내는 문장은 영어이고 화면이 바꾸지
// 않습니다.
import { useSyncExternalStore } from "react";
import { readText, writeText } from "./storage";

export type Lang = "ko" | "en";

/** 언어마다의 사전입니다. */
export type Messages<M> = Record<Lang, M>;

/** 고를 수 있는 언어와, 그 언어로 적은 이름입니다. */
export const LANG_LABELS: Record<Lang, string> = { ko: "한국어", en: "English" };

let current: Lang = "en";
let storageKey = "";
const listeners = new Set<() => void>();

/** 저장한 언어를 읽습니다. 앱이 화면을 그리기 전에 한 번 부릅니다. */
export function initLang(key: string) {
  storageKey = key;
  const saved = readText(key);
  apply(saved === "ko" || saved === "en" ? saved : browserLang());
}

/** 고른 언어가 없을 때의 언어입니다. 브라우저의 언어가 한국어이면 한국어이고 아니면 영어입니다. */
function browserLang(): Lang {
  return navigator.language.toLowerCase().startsWith("ko") ? "ko" : "en";
}

export function setLang(lang: Lang) {
  apply(lang);
  writeText(storageKey, lang);
  for (const listener of listeners) listener();
}

function apply(lang: Lang) {
  current = lang;
  document.documentElement.lang = lang;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** 지금 언어입니다. 언어를 바꾸면 이 훅을 쓴 컴포넌트를 다시 그립니다. */
export function useLang(): Lang {
  return useSyncExternalStore(subscribe, () => current);
}

/** 지금 언어의 사전입니다. 언어를 바꾸면 이 훅을 쓴 컴포넌트를 다시 그립니다. */
export function useMessages<M>(messages: Messages<M>): M {
  return messages[useLang()];
}

/** 지금 언어의 사전입니다. 컴포넌트가 아닌 함수가 씁니다. */
export function pick<M>(messages: Messages<M>): M {
  return messages[current];
}
