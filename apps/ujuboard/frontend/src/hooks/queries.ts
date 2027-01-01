// 서버의 문서를 읽고 바꾸는 훅입니다.
//
// 요청의 키에 그 답을 정하는 것을 모두 넣습니다. 모델의 코드와 상품이 바뀌면 그래프와 소스를, 계산 번호가 바뀌면 값을
// 새 키로 다시 읽으므로 받아 둔 답을 따로 버리지 않습니다. 폴더의 파일을 읽은 답만 예외입니다(`FILES`).

import {
  keepPreviousData,
  type MutationState,
  queryOptions,
  useIsMutating,
  useMutation,
  useMutationState,
  useQueries,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from "@tanstack/react-query";
import { api, isConflict } from "@/api/client";
import type {
  AppliedTable,
  CellEdit,
  Model,
  TablePage,
  TableQuery,
  TableRow,
  TableState,
  Variable,
} from "@/api/types";
import { READONLY } from "@/lib/readonly";
import { useBoardStore } from "@/store/useBoardStore";

const MODEL = ["model"];

/** 답이 폴더의 파일에 있는 요청입니다. 보드 밖에서 바뀐 파일은 키로 알 수 없어 「계산」할 때마다 다시 읽습니다. */
const FILES = ["policy-files", "tables", "table"];

/** 계산하는 요청입니다. 보기 파일을 여는 요청도 계산합니다. */
const COMPUTING: ReadonlySet<unknown> = new Set(["compute", "open-view"]);

// =============================================================================
// 모델과 실행 탭
// =============================================================================
/**
 * 모델과 실행 탭의 상태입니다. 모든 탭이 모델 하나를 함께 쓰므로, 이 창으로 돌아오면 다른 탭이 바꾼 상태를 다시
 * 읽습니다.
 */
export function useModel() {
  return useQuery({ queryKey: MODEL, queryFn: api.model, refetchOnWindowFocus: "always" });
}

/** 화면을 연 계정과 보드의 버전입니다. */
export function useMe() {
  return useQuery({ queryKey: ["me"], queryFn: api.me, staleTime: Infinity, retry: false });
}

/** 계약 폴더의 파일입니다. 빈 폴더 이름은 요청하지 않습니다. */
export function usePolicyFiles(folder: string) {
  return useQuery({
    queryKey: ["policy-files", folder],
    queryFn: () => api.policyFiles(folder),
    enabled: folder !== "",
    retry: false,
  });
}

/**
 * 모델의 상태를 바꾸는 요청입니다. 서버는 바뀐 모델 문서로 답합니다.
 *
 * 요청은 보낸 순서대로 하나씩 처리합니다. 그래서 늦게 온 답이 새 상태를 덮어쓰지 않습니다. 실패해도 「문제」와 상태가
 * 바뀌었을 수 있으므로 모델을 다시 읽습니다.
 */
function useModelChange<Args, Answer extends Model>(
  name: "compute" | "save-inputs" | "reset-inputs" | "open-view",
  change: (args: Args) => Promise<Answer>,
  applied: (answer: Answer) => void = () => {},
) {
  const client = useQueryClient();
  return useMutation({
    mutationKey: [...MODEL, name],
    scope: { id: "model" },
    mutationFn: change,
    onSuccess: (answer) => {
      client.setQueryData<Model>(MODEL, answer);
      applied(answer);
    },
    onError: () => client.invalidateQueries({ queryKey: MODEL }),
    onSettled: () => {
      if (COMPUTING.has(name)) for (const kind of FILES) void client.invalidateQueries({ queryKey: [kind] });
    },
  });
}

/** 마지막으로 보낸 모델 요청이 실패한 이유입니다. 다른 컴포넌트가 보낸 요청도 봅니다. */
export function useModelError(): Error | null {
  const errors = useMutationState({ filters: { mutationKey: MODEL }, select: (mutation) => mutation.state.error });
  return errors.at(-1) ?? null;
}

export function useCompute() {
  return useModelChange("compute", api.compute, () => useBoardStore.setState({ tablesChanged: false }));
}

/** 계산을 기다리고 있는지입니다. */
export function useComputing(): boolean {
  return useIsMutating({ mutationKey: MODEL, predicate: ({ options }) => COMPUTING.has(options.mutationKey?.[1]) }) > 0;
}

/** 실행 탭의 값을 이 PC 에 기억합니다. 계산하지 않습니다. */
export function useSaveInputs() {
  return useModelChange("save-inputs", api.saveInputs);
}

/** 실행 탭의 값을 처음 값으로 되돌리고 이 PC 의 기억을 지웁니다. 계산하지 않습니다. */
export function useResetInputs() {
  return useModelChange("reset-inputs", api.resetInputs, refillInputs);
}

/** 보기 파일을 이 보드에 적용하고 계산합니다. 파일이 고른 변수를 엽니다. */
export function useOpenViewFile() {
  return useModelChange("open-view", api.openViewFile, ({ variable }) => {
    refillInputs();
    useBoardStore.setState({ tablesChanged: false });
    if (variable) useBoardStore.getState().selectVariable(variable);
  });
}

function refillInputs() {
  useBoardStore.setState(({ inputsRevision }) => ({ inputsRevision: inputsRevision + 1 }));
}

// =============================================================================
// 그래프와 변수
// =============================================================================
/** 모델의 코드와 보는 상품이 정하는 문서입니다. 둘 가운데 하나가 바뀌면 다시 읽습니다. */
function useCodeQuery<T, Data = T>(
  [name, ...rest]: [string, ...unknown[]],
  read: () => Promise<T>,
  options: { enabled?: boolean; select?: (answer: T) => Data; placeholderData?: typeof keepPreviousData } = {},
) {
  const { data: model } = useModel();
  return useQuery({
    ...options,
    queryKey: [name, model?.digest, model?.product, ...rest],
    queryFn: read,
    enabled: model !== undefined && options.enabled !== false,
  });
}

/** 전체 그래프입니다. 코드가 바뀌면 새 그래프를 받을 때까지 앞의 그래프를 보입니다. */
export function useGraph() {
  return useCodeQuery(["graph"], api.graph, { placeholderData: keepPreviousData });
}

export function useVariables() {
  return useCodeQuery(["variables"], api.variables, { placeholderData: keepPreviousData });
}

const NO_VARIABLES = new Map<string, Variable>();
const byName = (variables: Variable[]) => new Map(variables.map((variable) => [variable.name, variable]));

/** 이름으로 찾는 변수 목록입니다. */
export function useVariableMap(): Map<string, Variable> {
  const options = { placeholderData: keepPreviousData, select: byName };
  return useCodeQuery(["variables"], api.variables, options).data ?? NO_VARIABLES;
}

export function useDependencies(name: string | null) {
  return useCodeQuery(["dependencies", name], () => api.dependencies(name!), { enabled: name !== null });
}

export function useSource(name: string | null) {
  return useCodeQuery(["source", name], () => api.source(name!), { enabled: name !== null });
}

// =============================================================================
// 계산한 값
// =============================================================================
/**
 * 계산 결과를 읽는 요청의 공통 설정입니다. 계산하기 전에는 요청하지 않습니다.
 *
 * 이 탭이 본 계산이 지금 계산이 아니면 서버가 409 로 거절합니다. 그러면 모델을 다시 읽고, 바뀐 계산 번호로 다시
 * 요청합니다.
 */
function useComputedQuery<T>(key: unknown[], read: (computedId: number) => Promise<T>, enabled: boolean) {
  const client = useQueryClient();
  const { data: model } = useModel();
  return useQuery({
    queryKey: [key[0], model?.computed_id, ...key.slice(1)],
    queryFn: () =>
      read(model!.computed_id).catch((error: Error) => {
        if (isConflict(error)) void client.invalidateQueries({ queryKey: MODEL });
        throw error;
      }),
    enabled: enabled && !!model?.computed,
    retry: (count, error) => count < 1 && !isConflict(error),
  });
}

/** 고른 변수, 필드, 축의 값입니다. */
export function useValue(name: string | null) {
  const field = useBoardStore((state) => state.field);
  const picked = useBoardStore((state) => state.picked);
  return useComputedQuery(["value", name, field, picked], (id) => api.value(name!, field, picked, id), name !== null);
}

/** Record 변수의 필드입니다. */
export function useFields(name: string | null) {
  return useComputedQuery(["fields", name], (id) => api.fields(name!, id), name !== null);
}

// =============================================================================
// 표
// =============================================================================
/** 실행 탭의 표 폴더에 있는 표와 고친 표의 목록입니다. */
export function useTables() {
  const folders = useTableFolders();
  return useQuery({ queryKey: ["tables", folders], queryFn: api.tables, enabled: !READONLY, retry: false });
}

/** 실행 탭의 표 폴더입니다. 폴더가 바뀌면 표 목록과 표를 다시 읽습니다. */
function useTableFolders(): string[] | null | undefined {
  return useModel().data?.inputs.table_dirs;
}

/** 변수가 읽는 표입니다. 읽은 표는 마지막 「계산」의 것이므로 계산 번호가 바뀌면 다시 읽습니다. */
export function useVariableTables(name: string | null) {
  const { data: model } = useModel();
  return useQuery({
    queryKey: ["variable-tables", model?.digest, model?.computed_id, name],
    queryFn: () => api.variableTables(name!),
    enabled: name !== null && !READONLY,
    retry: false,
  });
}

/** 표를 나눠 읽는 행 수입니다. */
const PAGE_ROWS = 200;
const pageOf = (row: number) => Math.floor(row / PAGE_ROWS);

function tablePage(folders: string[] | null | undefined, name: string, page: number, query: TableQuery) {
  return queryOptions({
    queryKey: ["table", folders, name, query, page],
    queryFn: () => api.table(name, page * PAGE_ROWS, PAGE_ROWS, query),
    retry: false,
  });
}

/** 표의 첫 쪽입니다. 열과, 표 전체의 상태를 읽습니다. 조건을 바꿔도 다시 읽지 않습니다. */
export function useTable(name: string) {
  return useQuery(tablePage(useTableFolders(), name, 0, { filters: {}, sort: null }));
}

/** 조건에 맞는 행입니다. 받은 쪽의 행만 있습니다. */
export interface TableRows {
  /** 줄(조건에 맞고 정렬한 행 사이의 순서)로 찾습니다. */
  rows: Map<number, TableRow>;
  /** 조건에 맞는 행 수입니다. */
  total: number;
  /** 저장한 값이 원본과 다른 값과, 저장하지 않은 값입니다. `cellKey` 로 찾습니다. */
  edited: Set<string>;
  unsaved: Set<string>;
  error: Error | null;
}

/** 표의 값 하나를 찾는 글자입니다. `row` 는 원본에서의 행 번호입니다. */
export const cellKey = (row: number, col: number) => `${row}:${col}`;

function joinPages(pages: UseQueryResult<TablePage>[]): TableRows {
  const received = pages.flatMap(({ data }) => data ?? []);
  const cells = (name: "edited_cells" | "unsaved_cells") =>
    new Set(received.flatMap((page) => page[name].map(([row, col]) => cellKey(row, col))));
  return {
    rows: new Map(received.flatMap(({ offset, rows }) => rows.map((row, i) => [offset + i, row] as const))),
    total: received[0]?.total ?? 0,
    edited: cells("edited_cells"),
    unsaved: cells("unsaved_cells"),
    error: pages.find(({ error }) => error)?.error ?? null,
  };
}

/** 화면에 보이는 줄(`first` 부터 `last`)이 있는 쪽들을 읽습니다. 행 수를 알려고 첫 쪽도 읽습니다. */
export function useTableRows(name: string, query: TableQuery, [first, last]: [number, number]): TableRows {
  const folders = useTableFolders();
  const pages = new Set([0]);
  for (let page = pageOf(first); page <= pageOf(last); page++) pages.add(page);
  return useQueries({
    queries: [...pages].map((page) => tablePage(folders, name, page, query)),
    combine: joinPages,
  });
}

const TABLE_CHANGE = ["table-change"];

/** 표 하나를 바꾸는 요청의 인자입니다. */
interface TableArgs {
  name: string;
}

/**
 * 표를 바꾸는 요청입니다. 바꾼 뒤 표 목록과 표를 다시 읽습니다.
 *
 * 요청은 보낸 순서대로 하나씩 처리하고, 표를 다시 받은 뒤에 끝납니다. `recompute` 는 계산이 읽는 표가 바뀌어 다시
 * 계산해야 값에 반영되는 요청인지입니다.
 */
function useTableChange<Args, Answer extends TableState>(
  kind: string,
  change: (args: Args) => Promise<Answer>,
  recompute = false,
) {
  const client = useQueryClient();
  return useMutation({
    mutationKey: [...TABLE_CHANGE, kind],
    scope: { id: "tables" },
    mutationFn: change,
    onSuccess: ({ edited_tables, unsaved_tables }) => {
      client.setQueryData<Model>(MODEL, (model) => model && { ...model, edited_tables, unsaved_tables });
      if (recompute) useBoardStore.setState({ tablesChanged: true });
      return client.invalidateQueries({ predicate: ({ queryKey: [name] }) => name === "tables" || name === "table" });
    },
  });
}

/** 표에 마지막으로 보낸 요청의 결과입니다. 다른 컴포넌트가 보낸 요청도 봅니다. */
export function useLastTableChange(table: string) {
  const changes = useMutationState({
    filters: { mutationKey: TABLE_CHANGE },
    select: ({ state }) => state as MutationState<TableState | AppliedTable, Error, TableArgs | undefined>,
  });
  return changes.filter(({ variables }) => variables?.name === table).at(-1);
}

interface EditArgs extends TableArgs {
  edits: CellEdit[];
}

/** 값을 고칩니다. 저장하기 전에는 서버의 메모리에만 있고 계산에 쓰지 않습니다. */
export function useEditTable() {
  return useTableChange("edit", ({ name, edits }: EditArgs) => api.editTable(name, edits));
}

/** 보냈지만 아직 표에 반영되지 않은 값입니다. `cellKey` 로 찾습니다. */
export function usePendingEdits(table: string): Map<string, string> {
  const edits = useMutationState({
    filters: { mutationKey: [...TABLE_CHANGE, "edit"], status: "pending" },
    select: ({ state }) => state.variables as EditArgs,
  });
  const sent = edits.filter(({ name }) => name === table).flatMap((change) => change.edits);
  return new Map(sent.map(({ row, col, value }) => [cellKey(row, col), value]));
}

export function useUndoTable() {
  return useTableChange("undo", ({ name }: TableArgs) => api.undoTable(name));
}

export function useRedoTable() {
  return useTableChange("redo", ({ name }: TableArgs) => api.redoTable(name));
}

/** 저장하지 않은 수정을 버립니다. */
export function useDiscardTable() {
  return useTableChange("discard", ({ name }: TableArgs) => api.discardTable(name));
}

/** 고친 표를 이 PC 의 사용자 폴더에 저장합니다. 원본에는 쓰지 않습니다. */
export function useSaveTable() {
  return useTableChange("save", ({ name }: TableArgs) => api.saveTable(name), true);
}

export function useSaveTables() {
  return useTableChange("save-all", api.saveTables, true);
}

/** 고친 표와 저장하지 않은 수정을 버리고 원본으로 되돌립니다. */
export function useRevertTable() {
  return useTableChange("revert", ({ name }: TableArgs) => api.revertTable(name), true);
}

/** 고친 표로 원본 파일을 덮어씁니다. 계산이 읽는 값은 그대로입니다. */
export function useApplyTable() {
  return useTableChange("apply", ({ name, overwriteChanged }: TableArgs & { overwriteChanged: boolean }) =>
    api.applyTable(name, overwriteChanged),
  );
}
