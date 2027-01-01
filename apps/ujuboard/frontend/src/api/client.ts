// 서버의 `/api/*` 를 부르는 함수입니다.

import { pick } from "@uju/board-ui/i18n";
import { APP } from "@/lib/messages";
import type {
  AppliedTable,
  CellEdit,
  Definition,
  Dependencies,
  Field,
  Graph,
  Inputs,
  Me,
  Model,
  OpenedView,
  PolicyFiles,
  Problem,
  Status,
  TableList,
  TablePage,
  TableQuery,
  TableState,
  Variable,
  VariableTable,
  VariableValue,
  ViewFile,
} from "./types";

/** 실패한 요청입니다. 서버가 이유를 보냈으면 `reason` 에 있습니다. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly reason: (Status & { problem?: Problem }) | null,
    message?: string,
  ) {
    super(reason?.title ?? message ?? pick(APP).requestFailed(status));
  }
}

/** 이 화면이 읽은 뒤에 서버의 상태가 바뀌어 거절한 요청인지입니다. 같은 요청을 다시 보내도 거절합니다. */
export const isConflict = (error: Error) => error instanceof ApiError && error.status === 409;

/** 화면에 보일 실패 알림입니다. 모델 코드의 「문제」가 있으면 자세한 내용은 그 상자에 있으므로 제목만 남깁니다. */
export function failureStatus(error: Error): Status {
  const reason = error instanceof ApiError ? error.reason : null;
  if (!reason) return { level: "error", title: error.message, detail: null };
  return { level: "error", title: reason.title, detail: reason.problem ? null : reason.detail };
}

/** 본문의 `detail` 은 알림 하나이거나 글자 하나입니다. 서버가 아닌 프록시가 답했으면 JSON 이 아닐 수 있습니다. */
async function failure(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  const detail = body?.detail;
  if (typeof detail === "string") return new ApiError(response.status, null, detail);
  return new ApiError(response.status, detail?.title ? detail : null);
}

/** 서버가 넣은 `<base href>` 를 기준으로 부르므로 프록시의 하위 경로에서도 동작합니다. */
async function request<T>(path: string, options: { method?: string; body?: unknown } = {}): Promise<T> {
  const response = await fetch(new URL(`api${path}`, document.baseURI), {
    method: options.method,
    headers: { "Content-Type": "application/json" },
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  if (!response.ok) throw await failure(response);
  return response.json();
}

/** 쿼리 문자열입니다. 값이 없거나 빈 항목은 뺍니다. */
function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const given = Object.entries(params).filter(([, value]) => value !== undefined && value !== null && value !== "");
  return given.length ? `?${new URLSearchParams(given.map(([key, value]) => [key, String(value)]))}` : "";
}

/** 비어 있지 않은 행 조건만 JSON 으로 적습니다. */
function filterText(filters: Record<string, string>): string {
  const given = Object.entries(filters).filter(([, condition]) => condition.trim() !== "");
  return given.length ? JSON.stringify(Object.fromEntries(given)) : "";
}

const path = encodeURIComponent;

export const api = {
  me: () => request<Me>("/me"),

  // ---- 모델과 실행 탭 -----------------------------------------------------------------------------
  model: () => request<Model>("/model"),
  compute: (inputs: Inputs) => request<Model>("/model/compute", { method: "POST", body: inputs }),
  saveInputs: (inputs: Inputs) => request<Model>("/inputs", { method: "POST", body: inputs }),
  resetInputs: () => request<Model>("/inputs/reset", { method: "POST" }),
  policyFiles: (folder: string) => request<PolicyFiles>(`/policy-files${qs({ folder })}`),
  viewFile: (variable: string | null) => request<ViewFile>(`/view-file${qs({ variable })}`),
  openViewFile: (content: string) => request<OpenedView>("/view-file", { method: "POST", body: { content } }),

  // ---- 그래프와 변수 ------------------------------------------------------------------------------
  graph: () => request<Graph>("/graph"),
  variables: () => request<Variable[]>("/variables"),
  dependencies: (name: string) => request<Dependencies>(`/variables/${path(name)}/dependencies`),
  source: (name: string) => request<Definition>(`/variables/${path(name)}/source`),
  variableTables: (name: string) => request<VariableTable[]>(`/variables/${path(name)}/tables`),

  // 화면이 본 계산 번호(`Model.computed_id`)를 함께 보냅니다. 다른 탭이 다시 계산했으면 서버가 409 로 거절합니다.
  fields: (name: string, computedId: number) =>
    request<Field[]>(`/variables/${path(name)}/fields${qs({ computed_id: computedId })}`),
  /** `picked` 는 축마다 고른 번호이고, null 은 그 축의 전부입니다. `full` 이면 표의 행을 전부 받습니다. */
  value: (name: string, field: string | null, picked: (number | null)[], computedId: number, full = false) =>
    request<VariableValue>(
      `/variables/${path(name)}/value${qs({
        field,
        dim: picked.map((index) => index ?? "all").join(","),
        full: full || undefined,
        computed_id: computedId,
      })}`,
    ),

  // ---- 표 -----------------------------------------------------------------------------------------
  tables: () => request<TableList>("/tables"),
  table: (name: string, offset: number, limit: number, { filters, sort }: TableQuery) =>
    request<TablePage>(`/tables/${path(name)}${qs({ offset, limit, filter: filterText(filters), sort })}`),
  editTable: (name: string, edits: CellEdit[]) =>
    request<TableState>(`/tables/${path(name)}/cells`, { method: "POST", body: { edits } }),
  undoTable: (name: string) => request<TableState>(`/tables/${path(name)}/undo`, { method: "POST" }),
  redoTable: (name: string) => request<TableState>(`/tables/${path(name)}/redo`, { method: "POST" }),
  saveTable: (name: string) => request<TableState>(`/tables/${path(name)}/save`, { method: "POST" }),
  saveTables: () => request<TableState>("/tables/save", { method: "POST" }),
  discardTable: (name: string) => request<TableState>(`/tables/${path(name)}/draft`, { method: "DELETE" }),
  revertTable: (name: string) => request<TableState>(`/tables/${path(name)}/edits`, { method: "DELETE" }),
  applyTable: (name: string, overwriteChanged: boolean) =>
    request<AppliedTable>(`/tables/${path(name)}/apply${qs({ overwrite_changed: overwriteChanged || undefined })}`, {
      method: "POST",
    }),
  openTableFolder: () => request<{ opened: string }>("/tables/open-folder", { method: "POST" }),
};
