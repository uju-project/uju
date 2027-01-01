/** 글자를 입력하는 요소인지입니다. 이 요소에 포커스가 있으면 글자 키를 단축키로 쓰지 않습니다. */
export function isTextInput(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || target.matches("input, textarea, select"));
}
