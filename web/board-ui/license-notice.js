// 번들에 들어간 npm 패키지의 라이선스 고지를 빌드 결과에 `THIRD-PARTY-LICENSES.txt` 로 씁니다.
//
// wheel 에는 화면의 빌드 결과만 들어가고 `node_modules` 는 들어가지 않습니다. 압축한 번들에서는 패키지의 라이선스 주석도
// 지워지므로, 고지를 따로 쓰지 않으면 MIT·Apache-2.0 이 요구하는 저작권 표시와 허가 문구 없이 남의 코드를 배포하게 됩니다.
import fs from "node:fs";
import path from "node:path";

const NOTICE_FILE = /^(licen[cs]e|copying|notice)(\.|-|$)/i;

const MIT_TEXT = `Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.`;

/**
 * 모듈 파일이 속한 패키지의 폴더입니다. `node_modules` 밖의 파일(이 저장소의 코드)은 null 입니다.
 * Vite 는 Windows 에서도 모듈 경로를 `/` 로 넘기므로 두 구분자를 모두 받습니다.
 */
function packageDir(id) {
  const parts = id.replace(/^\0+/, "").split("?")[0].split(/[\\/]/);
  const at = parts.lastIndexOf("node_modules");
  if (at < 0 || at + 1 >= parts.length) return null;
  const scoped = parts[at + 1].startsWith("@");
  return parts.slice(0, at + (scoped ? 3 : 2)).join(path.sep);
}

/** 라이선스 파일을 싣지 않은 MIT 패키지의 고지입니다. 저작권자는 `package.json` 의 author 입니다. */
function mitFromAuthor(meta) {
  const author = typeof meta.author === "string" ? meta.author : meta.author?.name;
  if (meta.license !== "MIT" || !author) return null;
  return `MIT License\n\nCopyright (c) ${author.replace(/\s*[<(].*$/, "")}\n\n${MIT_TEXT}`;
}

/**
 * 앱의 `pyproject.toml` 이 적은 라이선스입니다(`license = "A AND B"`). 그 줄이 없으면 null 입니다.
 */
function declaredLicenses(pyproject) {
  const found = /^license = "(.*)"$/m.exec(fs.readFileSync(pyproject, "utf8"));
  return found ? new Set(found[1].split(" AND ")) : null;
}

/** 패키지의 라이선스가 앱이 적은 것 가운데 있는지입니다. 둘 가운데 하나를 고르는 `(A OR B)` 는 한쪽만 있으면 됩니다. */
function covers(declared, license) {
  if (typeof license !== "string") return false;
  return license
    .replace(/^\((.*)\)$/, "$1")
    .split(" OR ")
    .some((name) => declared.has(name));
}

/** 폴더 바로 아래에 있는 라이선스 파일의 내용입니다. */
function noticeTextsIn(dir) {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((name) => NOTICE_FILE.test(name) && fs.statSync(path.join(dir, name)).isFile())
    .sort()
    .map((name) => fs.readFileSync(path.join(dir, name), "utf8").replace(/\r\n/g, "\n").trim());
}

/** 패키지가 실은 라이선스 파일의 내용입니다. 패키지 폴더에 없으면 배포 폴더 `dist` 에서 찾습니다(글꼴 패키지). */
function noticeTexts(dir) {
  const texts = noticeTextsIn(dir);
  return texts.length > 0 ? texts : noticeTextsIn(path.join(dir, "dist"));
}

/**
 * 패키지 하나의 고지입니다. 라이선스 파일이 없는 MIT 패키지는 author 로 고지를 만들고, 그것도 안 되면 빌드를 멈춥니다.
 * 저작권 표시와 허가 문구 없이 배포하는 패키지가 조용히 생기면 안 됩니다.
 */
function notice(dir, declared) {
  const meta = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
  if (declared && !covers(declared, meta.license)) {
    throw new Error(
      `${meta.name}@${meta.version} 의 라이선스 ${JSON.stringify(meta.license)} 가 앱의 pyproject.toml 의 license 에 없습니다. ` +
        "license 에 더하세요",
    );
  }
  const texts = noticeTexts(dir);
  if (texts.length === 0) {
    const text = mitFromAuthor(meta);
    if (text === null) {
      throw new Error(
        `${meta.name}@${meta.version} 에 라이선스 파일이 없습니다. 고지를 만들 방법을 license-notice.js 에 더하세요`,
      );
    }
    texts.push(text);
  }
  const head = `${meta.name} ${meta.version}\nLicense: ${meta.license}`;
  return { key: `${meta.name}@${meta.version}`, text: [head, ...texts].join("\n\n") };
}

/**
 * @param {{ pyproject: string, extra?: string[] }} options `pyproject` 는 앱의 `pyproject.toml` 입니다. 거기 적힌
 *   `license` 에 없는 라이선스의 패키지가 번들에 들어오면 빌드를 멈춥니다. wheel 의 라이선스 표기가 번들을 따라가게
 *   합니다. `extra` 는 모듈로 import 하지 않지만 결과물에 코드가 들어가는 패키지의 폴더입니다. Tailwind 는 기본 스타일을
 *   CSS 에 써넣습니다.
 * @returns {import("vite").Plugin}
 */
export function licenseNotice({ pyproject, extra = [] }) {
  return {
    name: "uju-license-notice",
    apply: "build",
    generateBundle(_options, bundle) {
      const dirs = new Set(extra);
      for (const chunk of Object.values(bundle)) {
        if (chunk.type !== "chunk") continue;
        for (const id of chunk.moduleIds) {
          const dir = packageDir(id);
          if (dir) dirs.add(dir);
        }
      }
      if (dirs.size === extra.length) {
        throw new Error("번들에서 npm 패키지를 하나도 찾지 못했습니다. 모듈 경로를 읽는 방법이 맞는지 확인하세요");
      }
      const declared = declaredLicenses(pyproject);
      const notices = new Map();
      for (const dir of dirs) {
        const { key, text } = notice(dir, declared);
        notices.set(key, text);
      }
      const rule = `\n\n${"-".repeat(78)}\n\n`;
      const body = [...notices.keys()].sort().map((key) => notices.get(key));
      const intro =
        "This application bundles the following third-party packages. " +
        "Each is listed with its license and copyright notice.";
      this.emitFile({
        type: "asset",
        fileName: "THIRD-PARTY-LICENSES.txt",
        source: [intro, ...body].join(rule) + "\n",
      });
    },
  };
}
