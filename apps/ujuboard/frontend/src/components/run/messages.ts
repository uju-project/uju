// 실행 탭의 문장입니다.

const ko = {
  title: "실행 설정",
  reset: (source: string) => `${source} 값으로 되돌리기`,
  resetHint: (source: string) =>
    `입력을 ${source} 의 값으로 되돌리고, 이 PC 가 기억한 값을 지웁니다. 계산은 하지 않습니다.`,
  unset: "(없음)",
  modelFolder: "모델 폴더 (읽기 전용)",
  tableDirs: "table_dirs (한 줄에 한 폴더)",
  policyDir: "policy_dir (계약 폴더)",
  policyFile: "policy_filepath (계약 파일)",
  policyFileHint: "계약 파일이 상품을 정합니다. 상품은 계산한 뒤에 바뀝니다.",
  policyDirHint: "계약 폴더를 입력하면 그 폴더의 파일을 고를 수 있습니다.",
  policyDirMissing: "계약 폴더를 찾지 못했습니다.",
  noPolicyFiles: "이 폴더에는 parquet 파일이 없습니다.",
  listing: "목록을 읽는 중…",
  pickPolicyFile: "계약 파일 선택…",

  editedTables: (count: number) => `고친 표 ${count}개를 원본 대신 씁니다.`,
  unsavedTables: (count: number) => `저장하지 않은 표 ${count}개`,
  showTables: "표 보기",

  computeVars: "계산할 변수",
  addVariable: "변수 추가…",
  remove: (name: string) => `${name} 삭제`,
  pickComputeVars: "계산할 변수를 하나 이상 고르세요.",
  notComputed: "아직 계산하지 않았습니다. 입력을 확인하고 「계산」을 누르세요.",
  inputsChanged: "마지막으로 계산한 뒤에 입력이 바뀌었습니다. 「계산」을 누르면 새 입력으로 계산합니다.",
  tablesChanged: "마지막으로 계산한 뒤에 표가 바뀌었습니다. 「계산」을 누르면 저장한 표로 계산합니다.",
  compute: "계산",
  computing: "계산 중…",
  computeReadsSaved: "계산은 저장한 표만 읽습니다.",
  saveAndCompute: "저장하고 계산",
  computeSaved: "저장하지 않고 계산",
  cancel: "취소",

  saveView: "보기 파일 저장",
  saveViewHint: (suffix: string) =>
    `실행 입력과 고른 변수를 ${suffix} 파일로 저장합니다. 계산한 값은 들어 있지 않습니다.`,
  openView: "보기 파일 열기",
  openViewHint: (suffix: string) => `${suffix} 파일의 실행 입력으로 계산합니다. 파일을 이 창에 끌어다 놓아도 됩니다.`,
  viewSaved: "보기 파일을 저장했습니다.",
  viewSaveFailed: "보기 파일을 저장하지 못했습니다.",
};

const en: typeof ko = {
  title: "Run settings",
  reset: (source) => `Reset to ${source}`,
  resetHint: (source) =>
    `Resets the inputs to the values in ${source} and forgets the values kept on this PC. Does not compute.`,
  unset: "(not set)",
  modelFolder: "Model folder (read-only)",
  tableDirs: "table_dirs (one folder per line)",
  policyDir: "policy_dir (policy folder)",
  policyFile: "policy_filepath (policy file)",
  policyFileHint: "The policy file sets the product. The product changes when you compute.",
  policyDirHint: "Enter a policy folder to choose a file in it.",
  policyDirMissing: "The policy folder was not found.",
  noPolicyFiles: "This folder has no parquet files.",
  listing: "Reading the list…",
  pickPolicyFile: "Choose a policy file…",

  editedTables: (count) => `${count} edited ${count === 1 ? "table is" : "tables are"} used instead of the originals.`,
  unsavedTables: (count) => `${count} unsaved ${count === 1 ? "table" : "tables"}`,
  showTables: "Show tables",

  computeVars: "Variables to compute",
  addVariable: "Add a variable…",
  remove: (name) => `Remove ${name}`,
  pickComputeVars: "Choose at least one variable to compute.",
  notComputed: "Nothing has been computed yet. Check the inputs and press Compute.",
  inputsChanged: "The inputs changed after the last compute. Press Compute to use the new inputs.",
  tablesChanged: "Tables changed after the last compute. Press Compute to use the saved tables.",
  compute: "Compute",
  computing: "Computing…",
  computeReadsSaved: "Compute reads saved tables only.",
  saveAndCompute: "Save and compute",
  computeSaved: "Compute without saving",
  cancel: "Cancel",

  saveView: "Save view file",
  saveViewHint: (suffix) =>
    `Saves the run inputs and the selected variable as a ${suffix} file. Computed values are not included.`,
  openView: "Open view file",
  openViewHint: (suffix) =>
    `Computes with the run inputs in a ${suffix} file. You can also drop the file on this window.`,
  viewSaved: "View file saved.",
  viewSaveFailed: "Could not save the view file.",
};

export const RUN = { ko, en };
