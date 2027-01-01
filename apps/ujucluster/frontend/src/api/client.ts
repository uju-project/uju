import { readText, writeText } from "@uju/board-ui/storage";
import type { AdminState, AuditRow, ClusterNode, CredentialInfo, Job, JobDetail, Me, SubmitBody } from "./types";

// =============================================================================
// 개발 모드의 계정
// =============================================================================

const DEV_USER_KEY = "ujucluster.devUser";

/**
 * 개발 모드의 조정자에 nginx 없이 접속할 때 쓰는 계정입니다. 이 브라우저에 저장합니다. 운영에서는 비어 있습니다.
 */
export const devUser = (): string => readText(DEV_USER_KEY) ?? "";

export const setDevUser = (account: string) => writeText(DEV_USER_KEY, account || null);

/** 개발 모드의 조정자가 계정을 요구한 응답인지입니다. */
export const needsDevUser = (error: unknown): boolean =>
  error instanceof ApiError && error.status === 401 && error.scheme.startsWith("Ujucluster-Header");

/** 헤더에는 latin-1 글자만 넣을 수 있어, 계정의 UTF-8 바이트를 한 글자씩 적습니다. 조정자가 되돌립니다. */
const headerText = (text: string): string => String.fromCharCode(...new TextEncoder().encode(text));

// =============================================================================
// 요청
// =============================================================================

class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    /** 401 응답의 `WWW-Authenticate` 값입니다. */
    readonly scheme: string,
  ) {
    super(message);
  }
}

/**
 * 조정자에 요청합니다. 경로를 `document.baseURI` 에서 찾으므로 프록시의 하위 경로에서도 동작합니다.
 *
 * 운영에서는 브라우저와 nginx 가 Windows 계정으로 로그인을 처리하므로 여기서는 계정을 다루지 않습니다.
 */
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  // 조정자는 상태를 바꾸는 요청에 이 헤더를 요구합니다. 브라우저가 계정을 알아서 붙이므로, 이 헤더가 없으면 다른
  // 사이트의 페이지가 사용자 모르게 보낸 요청과 구별되지 않습니다.
  const headers: Record<string, string> = { Accept: "application/json", "X-Ujucluster-Request": "1" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  // 운영의 nginx 는 이 헤더를 언제나 덮어씁니다.
  if (devUser()) headers["X-Remote-User"] = headerText(devUser());
  const response = await fetch(new URL(`api${path}`, document.baseURI), {
    method,
    headers,
    credentials: "same-origin",
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.ok) return (await response.json()) as T;
  // 프록시가 만든 오류 응답은 JSON 이 아닙니다.
  const failure = (await response.json().catch(() => null)) as { error?: string } | null;
  const message = failure?.error ?? `HTTP ${response.status}`;
  throw new ApiError(message, response.status, response.headers.get("WWW-Authenticate") ?? "");
}

const node = (name: string) => `/nodes/${encodeURIComponent(name)}`;

export const api = {
  me: () => request<Me>("GET", "/me"),
  jobs: (mine: boolean) => request<Job[]>("GET", `/jobs?mine=${mine}`),
  job: (id: number) => request<JobDetail>("GET", `/jobs/${id}`),
  submit: (body: SubmitBody) => request<Job>("POST", "/jobs", body),
  cancel: (id: number) => request<Job>("POST", `/jobs/${id}/cancel`),
  requeue: (id: number) => request<Job>("POST", `/jobs/${id}/requeue`),
  retry: (id: number) => request<Job>("POST", `/jobs/${id}/retry`),
  resubmit: (id: number, force: boolean) => request<Job>("POST", `/jobs/${id}/resubmit`, { force }),
  setPriority: (id: number, priority: string) => request<Job>("PUT", `/jobs/${id}/priority`, { priority }),
  nodes: () => request<ClusterNode[]>("GET", "/nodes"),
  approveNode: (name: string) => request<ClusterNode>("POST", `${node(name)}/approve`),
  setNodeState: (name: string, state: AdminState) => request<ClusterNode>("PUT", `${node(name)}/state`, { state }),
  credentials: () => request<CredentialInfo>("GET", "/credentials"),
  setCredential: (password: string) => request<unknown>("PUT", "/credentials", { password }),
  deleteCredential: () => request<unknown>("DELETE", "/credentials"),
  audit: (limit: number) => request<AuditRow[]>("GET", `/audit-events?limit=${limit}`),
};
