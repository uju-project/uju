// 서버(`/api/*`)와 주고받는 문서의 타입입니다. 문서는 `ujuboard/server/api/` 의 라우트가 만듭니다.

// =============================================================================
// 모델과 실행 탭
// =============================================================================
/** 실행 탭의 값입니다. 적지 않은 값은 null 입니다. */
export interface Inputs {
  valuation_year: number | null;
  valuation_month: number | null;
  projection_months: number | null;
  global_table_name: string | null;
  run_id: number | null;
  table_dirs: string[] | null;
  policy_filepath: string | null;
  policy_id: number | null;
  scenario_id: number | null;
  /** 「계산」이 계산할 변수입니다. 처음 값은 `uju.toml` 의 기록 변수입니다. */
  compute_vars: string[] | null;
  /** 계약 파일을 고를 폴더입니다. 모델에 넘기지 않습니다. */
  policy_dir: string | null;
}

/** 상태 줄과 요청 결과에 보이는 알림 하나입니다. */
export interface Status {
  level: "success" | "warning" | "error" | "info";
  title: string;
  detail: string | null;
}

/** 문제가 난 모델 코드의 줄 하나입니다. */
export interface ProblemLocation {
  /** 모델 폴더 기준의 경로(`mymodel/core.py`)입니다. */
  file: string;
  /** 절대 경로입니다. VS Code 로 엽니다. */
  path: string;
  line: number;
  function: string;
  /** 함수가 그래프의 변수이면 그 이름입니다. */
  variable: string | null;
  code: string;
}

/** 모델 코드를 읽거나 계산하다 실패한 이유입니다. */
export interface Problem {
  /** 실패한 단계의 영어 이름입니다. 한국어 이름은 `lib/messages.ts` 에 있습니다. */
  stage: string;
  kind: string;
  message: string;
  /** 바깥 호출부터 실패한 줄까지의 순서입니다. */
  locations: ProblemLocation[];
  traceback: string;
}

/** 모델과 실행 탭의 지금 상태입니다. 상태를 바꾸는 요청도 이 문서로 답합니다. */
export interface Model {
  package: string;
  /** 사용자가 연 모델 폴더입니다. 보드가 계산하는 캐시 사본이 아닙니다. */
  folder: string;
  version: string | null;
  /** 모델 코드의 다이제스트입니다. 「계산」이 고친 코드를 다시 읽으면 바뀝니다. */
  digest: string | null;
  products: string[];
  /** 보는 상품입니다. 계약 파일이 정합니다. */
  product: string | null;
  variable_count: number;
  /** 보기 파일로 열었을 때 처음 고를 변수입니다. */
  initial_variable: string | null;
  inputs: Inputs;
  /** 「되돌리기」로 돌아갈 값과 그 값을 읽은 곳(`uju.toml` 이나 `view file`)입니다. */
  defaults: Inputs;
  defaults_from: string | null;
  status: Status | null;
  /** 마지막 「계산」이 실패한 이유입니다. */
  problem: Problem | null;
  /** 마지막으로 계산한 실행 탭의 값입니다. 계산한 적이 없으면 null 입니다. */
  computed: Inputs | null;
  /** 계산할 때마다 바뀌는 번호입니다. 값을 요청할 때 함께 보냅니다. */
  computed_id: number;
  edited_tables: string[];
  unsaved_tables: string[];
}

/** 연 보기 파일을 적용한 결과입니다. */
export interface OpenedView extends Model {
  /** 파일이 고른 변수입니다. */
  variable: string | null;
}

/** 내려받을 보기 파일입니다. */
export interface ViewFile {
  filename: string;
  content: string;
  /** 고친 표를 파일에 담지 않았다는 알림입니다. */
  note: string | null;
}

/** 계약 폴더의 파일입니다. */
export interface PolicyFiles {
  folder: string;
  files: { name: string; path: string }[];
}

/** 화면을 연 계정과 보드의 버전입니다. */
export interface Me {
  account: string | null;
  version: string;
}

// =============================================================================
// 그래프와 변수
// =============================================================================
export type DataKind = "scalar" | "array" | "record";

export interface GraphNode {
  id: string;
  degree: number;
  x: number;
  y: number;
}

/** `source` 가 `target` 을 사용합니다. */
export interface GraphEdge {
  source: string;
  target: string;
  kind: "strong" | "weak";
}

export interface Graph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

export interface Variable {
  name: string;
  time_dependent: boolean;
  data_kind: DataKind;
  dtype: string | null;
  shape: number[] | null;
  /** Record 의 스칼라 필드 수와 배열 필드 수입니다. */
  scalar_fields: number;
  array_fields: number;
  description: string | null;
}

/** Record 변수의 필드입니다. */
export interface Field {
  name: string;
  data_kind: DataKind;
  dtype: string;
  shape: number[] | null;
}

/** 의존하는 변수의 이름입니다. 같은 시점의 값을 읽으면 강한 의존이고, 다른 시점의 값을 읽으면 약한 의존입니다. */
export interface Neighbors {
  strong: string[];
  weak: string[];
}

export interface Dependencies {
  uses: Neighbors;
  used_by: Neighbors;
}

/** 소스에서 색을 나눌 이름이나 괄호 하나입니다. 줄과 위치는 0 부터 셉니다. */
export interface SourceMark {
  line: number;
  start: number;
  end: number;
  kind: "variable" | "function" | "constant" | "type" | "bracket0" | "bracket1" | "bracket2";
  /** 누르면 여는 변수와 그 필드입니다. */
  variable?: string;
  field?: string;
}

export interface Definition {
  name: string;
  module: string;
  class_name: string;
  start_line: number;
  source: string;
  marks: SourceMark[];
}

/** 변수가 읽는 표입니다. */
export interface VariableTable {
  name: string;
  /** 변수의 코드에 이름이 있습니다. */
  in_code: boolean;
  /** 마지막 「계산」에서 이 변수가 읽었습니다. 이름이 실행 중에 정해지는 표는 이 값으로만 알 수 있습니다. */
  read: boolean;
}

// =============================================================================
// 계산한 값
// =============================================================================
export type Cell = number | string | boolean | null;

export interface ValueTable {
  columns: { name: string; integer: boolean }[];
  rows: Cell[][];
  /** 행 수를 줄여 받았어도 전체 행 수입니다. */
  total: number;
}

/** 배열의 축 하나입니다. `index` 는 고른 번호이고, 전부 보이면 null 입니다. */
export interface Axis {
  size: number;
  index: number | null;
}

export interface ChartSeries {
  name: string;
  values: (number | null)[];
  integer: boolean;
}

export type VariableValue =
  | { name: string; kind: "scalar"; dtype: string; value: Cell; integer: boolean }
  /** 문자 값은 계열이 없고 표에만 있습니다. */
  | { name: string; kind: "timeseries"; x: number[]; series: ChartSeries[]; table: ValueTable; axes?: Axis[] }
  /** `transpose` 가 참이면 한 행의 표를 필드마다 한 줄로 보입니다. */
  | { name: string; kind: "table"; table: ValueTable; axes?: Axis[]; transpose?: boolean };

// =============================================================================
// 표
// =============================================================================
/** 표 목록의 표 하나입니다. */
export interface TableEntry {
  name: string;
  /** 계산이 이 이름으로 읽는 원본 파일입니다. 원본이 없어졌으면 null 입니다. */
  source: string | null;
  /** 저장한 고친 표가 있습니다. */
  edited: boolean;
  /** 저장하지 않은 수정이 있습니다. */
  unsaved: boolean;
  /** 고친 표를 만든 원본이 지금 원본과 다릅니다. */
  stale: boolean;
  /** 고친 표를 원본에 반영할 수 없는 이유입니다. */
  apply_blocked: string | null;
}

export interface TableList {
  /** 실행 탭의 표 폴더입니다. */
  folders: string[];
  /** 고친 표를 두는 폴더와, 「원본에 반영」이 원본을 복사해 두는 폴더입니다. */
  edits_folder: string;
  backups: string;
  tables: TableEntry[];
  /** 보드 서버가 이 PC 에 있어 폴더를 파일 탐색기로 열 수 있습니다. */
  can_open_folder: boolean;
}

/** 표의 행 조건과 정렬입니다. 열 이름은 `k0`(첫 키 열), `v2`(셋째 값 열)이고, 정렬 앞의 `-` 는 내림차순입니다. */
export interface TableQuery {
  filters: Record<string, string>;
  sort: string | null;
}

/** 열의 종류입니다. `other`(불리언, 날짜 등)는 고칠 수 없습니다. */
export type ColumnKind = "integer" | "number" | "text" | "other";

export interface TableRow {
  /** 원본에서의 행 번호입니다. 거르거나 정렬해도 바뀌지 않습니다. */
  row: number;
  keys: Cell[];
  values: Cell[];
}

/** 값 하나의 `[행 번호, 값 열의 위치]` 입니다. */
export type CellAddress = [row: number, col: number];

/** 표의 일부입니다. */
export interface TablePage extends TableEntry {
  /** 고칠 수 없는 키 열의 이름입니다. */
  keys: string[];
  columns: { name: string; kind: ColumnKind }[];
  rows: TableRow[];
  offset: number;
  /** 조건에 맞는 행 수와 표 전체의 행 수입니다. */
  total: number;
  total_all: number;
  /** `rows` 에서 저장한 값이 원본과 다른 값입니다. */
  edited_cells: CellAddress[];
  /** 표 전체에서 원본과 다른 값의 수입니다. 원본과 모양이 달라 세지 못하면 null 입니다. */
  edited_total: number | null;
  /** `rows` 에서 저장하지 않은 값과, 표 전체에서 저장하지 않은 값의 수입니다. */
  unsaved_cells: CellAddress[];
  unsaved_total: number;
  can_undo: boolean;
  can_redo: boolean;
}

/** 고칠 값 하나입니다. */
export interface CellEdit {
  row: number;
  col: number;
  value: string;
}

/** 표를 바꾼 뒤의 목록입니다. `Model` 의 같은 이름의 값과 같습니다. */
export type TableState = Pick<Model, "edited_tables" | "unsaved_tables">;

/** 「원본에 반영」의 결과입니다. 바꾼 원본과, 바꾸기 전의 원본을 복사한 파일입니다. */
export interface AppliedTable extends TableState {
  original: string;
  backup: string;
}
