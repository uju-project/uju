import { createHighlighterCoreSync } from "shiki/core";
import { createJavaScriptRegexEngine } from "shiki/engine/javascript";
import python from "shiki/langs/python.mjs";
import dark from "shiki/themes/dark-plus.mjs";
import light from "shiki/themes/light-plus.mjs";
import type { Definition, SourceMark } from "@/api/types";

const highlighter = createHighlighterCoreSync({
  langs: [python],
  themes: [light, dark],
  engine: createJavaScriptRegexEngine(),
});

/**
 * 소스를 색이 있는 HTML 로 바꿉니다.
 *
 * 파이썬 문법의 색은 shiki 가 정하고, 모델 안의 이름과 괄호의 색은 서버가 보낸 `marks` 가 정합니다. 두 테마의 색을 CSS
 * 변수로 함께 적으므로 테마를 바꿔도 다시 만들지 않습니다.
 */
export function highlight({ source, marks }: Definition): string {
  const indents = indentsOf(source.split("\n"));
  return highlighter.codeToHtml(source, {
    lang: "python",
    themes: { light: "light-plus", dark: "dark-plus" },
    defaultColor: false,
    decorations: marks.map(decoration),
    transformers: [{ line: (node, line) => void (node.properties.style = `--indent: ${indents[line - 1]}`) }],
  });
}

function decoration({ line, start, end, kind, variable, field }: SourceMark) {
  return {
    start: { line, character: start },
    end: { line, character: end },
    properties: { class: `source-${kind}`, "data-variable": variable, "data-field": field },
  };
}

/** 줄마다의 들여쓰기입니다. 빈 줄은 다음 줄의 들여쓰기를 따라 안내선이 끊기지 않습니다. */
function indentsOf(lines: string[]): number[] {
  const indents = lines.map((line) => (line.trim() ? line.length - line.trimStart().length : null));
  return indents.map((indent, i) => indent ?? indents.slice(i).find((below) => below !== null) ?? 0);
}
