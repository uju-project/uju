// 조정자가 쓰는 경로 규칙입니다(`ujucluster.paths`). 화면은 제출하기 전에 미리 알리는 데만 쓰고, 거절은 조정자가
// 합니다.

const isWindows = (path: string) => path.startsWith("\\\\") || /^[A-Za-z]:[\\/]/.test(path);

/**
 * 같은 폴더의 경로끼리 같아지는 비교용 문자열입니다. 끝의 구분자를 떼고, Windows 경로는 구분자와 대소문자도 맞춥니다.
 */
export function folderKey(path: string): string {
  const text = path.trim();
  if (!isWindows(text)) return text.replace(/\/+$/, "") || text;
  return text.replaceAll("/", "\\").replace(/\\+$/, "").toLowerCase();
}

/** 산출물 폴더를 비웠을 때 쓰는 폴더 `<작업 폴더>\out` 입니다. */
export function defaultOutDir(workDir: string): string {
  const work = workDir.trim();
  if (!work) return "";
  if (/[\\/]$/.test(work)) return `${work}out`;
  return work + (isWindows(work) ? "\\out" : "/out");
}
