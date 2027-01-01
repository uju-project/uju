import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

// preset(`tailwind-preset.js`)이 더한 글자 크기입니다. 여기에 없는 크기는 글자색으로 읽고, 뒤에 온 글자색이 그 크기를
// 지웁니다.
const merge = extendTailwindMerge({
  extend: { classGroups: { "font-size": [{ text: ["2xs", "meta", "ui", "shell", "shell-sm"] }] } },
});

/** 클래스 이름을 합칩니다. 거짓 값은 빼고, 같은 속성을 정하는 클래스가 겹치면 뒤에 온 것만 남깁니다. */
export function cn(...inputs: ClassValue[]): string {
  return merge(clsx(inputs));
}
