// 화면의 주소는 해시입니다. 서버는 `/` 하나만 주면 되고, 완료 알림 메일의 링크도 그 작업을 바로 엽니다.
//
//   #/jobs           작업 목록
//   #/jobs/12        작업 목록과, 오른쪽 패널에 작업 12
//   #/jobs/new       작업 목록과, 오른쪽 패널에 새 작업
//   #/jobs/new/12    작업 목록과, 오른쪽 패널에 작업 12 의 설정을 채운 새 작업
//   #/nodes          노드
//   #/audit          감사 기록
import { useSyncExternalStore } from "react";

/** 작업 목록의 오른쪽 패널에 여는 것입니다. */
export type JobsPanel = { kind: "none" } | { kind: "job"; id: number } | { kind: "new"; from: number | null };

export type Route = { page: "jobs"; panel: JobsPanel } | { page: "nodes" } | { page: "audit" };

export const JOBS = "#/jobs";
export const NEW_JOB = "#/jobs/new";
export const NODES = "#/nodes";
export const AUDIT = "#/audit";
export const jobPath = (id: number) => `${JOBS}/${id}`;
export const resubmitPath = (id: number) => `${NEW_JOB}/${id}`;

/** 화면에 없는 주소는 작업 목록으로 읽습니다. */
function parseRoute(hash: string): Route {
  const [, page, target, source] = hash.split("/");
  if (page === "nodes" || page === "audit") return { page };
  if (target === "new") return { page: "jobs", panel: { kind: "new", from: jobId(source) } };
  const id = jobId(target);
  return { page: "jobs", panel: id === null ? { kind: "none" } : { kind: "job", id } };
}

const jobId = (text = ""): number | null => (/^\d+$/.test(text) ? Number(text) : null);

export function useRoute(): Route {
  return parseRoute(useSyncExternalStore(watchHash, () => window.location.hash));
}

/** `history.pushState` 와 `replaceState` 는 이벤트를 일으키지 않으므로 `go` 가 이 이벤트로 알립니다. */
const MOVED = "ujucluster:moved";

function watchHash(onChange: () => void) {
  const events = ["hashchange", "popstate", MOVED];
  for (const name of events) window.addEventListener(name, onChange);
  return () => {
    for (const name of events) window.removeEventListener(name, onChange);
  };
}

const isPanel = (hash: string) => hash.startsWith(`${JOBS}/`);

/**
 * 주소를 옮깁니다. `replace` 이면 브라우저 기록에 새 항목을 더하지 않습니다.
 *
 * 열린 패널에서 다른 패널로 옮길 때도 항목을 더하지 않습니다. 그래야 브라우저의 뒤로 가기를 한 번 누르면 목록으로
 * 돌아갑니다. 새 항목에는 직전의 주소(`from`)를 적고, `closePanel` 이 그 값을 읽습니다.
 */
export function go(path: string, { replace = false } = {}) {
  const from = window.location.hash;
  if (path === from) return;
  if (replace || (isPanel(from) && isPanel(path))) window.history.replaceState(window.history.state, "", path);
  else window.history.pushState({ from }, "", path);
  window.dispatchEvent(new Event(MOVED));
}

/** `history.back()` 은 나중에 끝납니다. 그 사이에 다시 닫으면 두 번 돌아가므로 표시해 둡니다. */
let closing = false;

/**
 * 작업 목록의 오른쪽 패널을 닫습니다. 목록에서 연 패널이면 브라우저 기록을 하나 되돌립니다. 메일의 링크나 다른 화면에서
 * 연 패널은 되돌아갈 항목이 목록이 아니므로 지금 항목의 주소를 목록으로 바꿉니다.
 */
export function closePanel() {
  if (closing) return;
  const from: string | undefined = window.history.state?.from;
  if (from === undefined || !["", "#", "#/", JOBS].includes(from)) {
    go(JOBS, { replace: true });
    return;
  }
  closing = true;
  const done = () => {
    closing = false;
    window.removeEventListener("popstate", done);
    window.clearTimeout(timer);
  };
  // 되돌아갈 항목이 없으면 popstate 가 오지 않습니다.
  const timer = window.setTimeout(done, 500);
  window.addEventListener("popstate", done);
  window.history.back();
}
