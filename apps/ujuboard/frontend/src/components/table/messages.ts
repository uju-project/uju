// 표 목록과 표 탭의 문장입니다.

const ko = {
  none: "없음",
  close: "닫기",
  original: "원본",
  unsaved: "저장하지 않음",
  staleMark: "원본 바뀜",

  // 표 목록
  tableList: "표 목록",
  tables: "표",
  editsFolderHint: "고친 표 폴더를 열고, 고친 표를 원본에 반영합니다.",
  reload: "목록 다시 읽기",
  collapseAll: "모두 접기",
  findTable: "표 이름 검색",
  listFailed: (message: string) => `표 목록을 읽지 못했습니다. ${message}`,
  noFolders: "실행 탭에 표 폴더(table_dirs)를 입력하면 그 폴더의 표를 보고 고칠 수 있습니다.",
  openRunTab: "실행 탭 열기",
  noMatch: "이 이름의 표가 없습니다.",
  noTables: "표가 없습니다.",
  editedTables: "고친 표",
  editedTablesHint: (folder: string) =>
    `고친 표는 이 PC 의 사용자 폴더에 저장합니다. 원본 파일은 「원본에 반영」을 누를 때만 바뀝니다.\n${folder}`,
  variableTables: (variable: string) => `이 변수의 표 · ${variable}`,
  variableTablesHint:
    "지금 변수의 코드에 이름이 있는 표와, 마지막 「계산」에서 이 변수가 읽은 표입니다.\n" +
    "이름을 실행 중에 정하는 표는 「계산」한 뒤에, 그 계산에서 읽은 것만 보입니다.",
  noVariableTables: "코드에 이름이 있는 표도, 마지막 「계산」에서 읽은 표도 없습니다.",
  inCode: "코드에 이름이 있습니다",
  readInCompute: "마지막 「계산」에서 이 변수가 읽었습니다",
  hasUnsaved: "저장하지 않은 수정이 있습니다",
  usedInCompute: "계산은 고친 표를 읽습니다",
  originalChanged: "고친 뒤 원본이 바뀌었습니다",
  originalMissing: "원본이 표 폴더에 없습니다",
  readMark: "계산",
  editedMark: "고침",

  // 고친 표 폴더
  editsFolder: "고친 표 폴더",
  openFolder: "폴더 열기",
  copyPath: "경로 복사",
  copied: "복사했습니다",
  copyFailed: "복사하지 못했습니다",
  folderOnServer:
    "보드 서버가 다른 PC 에서 실행 중이라 여기서 폴더를 열 수 없습니다. 경로를 복사해 서버 PC 에서 여세요.",
  noEditedTables: "고친 표가 없습니다. 표 탭에서 값을 고치고 저장하면 여기에 보입니다.",
  backupsNote: "반영하기 전의 원본은 이 폴더의 backups 아래에 시각별로 복사해 둡니다.",

  // 원본에 반영
  apply: "원본에 반영",
  applyHint: "고친 표로 원본 파일을 덮어씁니다. 반영하기 전의 원본은 백업 폴더에 남기고, 고친 표는 지웁니다.",
  saveBeforeApply: "저장하지 않은 수정이 있습니다. 먼저 저장하세요.",
  nothingToApply: "저장한 고친 표가 없습니다.",
  confirmApply: (name: string) => `${name} 의 고친 표로 원본 파일을 덮어쓸까요?`,
  applyExplained:
    "반영하기 전의 원본은 백업 폴더에 남기고, 고친 표는 지웁니다. 다음 「계산」부터 원본을 읽습니다.",
  originalChangedWarning: "고친 뒤 원본이 바뀌었습니다. 덮어쓰면 바뀐 원본은 백업에만 남습니다.",
  confirmApplyAnyway: "그래도 고친 표로 원본을 덮어쓸까요?",
  applied: (backup: string) => `원본에 반영했습니다. 반영하기 전의 원본: ${backup}`,
  cannotApply: (reason: string) => `원본에 반영할 수 없습니다. ${reason}`,

  // 표 탭의 머리
  pickTable: "왼쪽 표 목록에서 표를 고르세요 (Alt+3)",
  readingTable: "표를 읽는 중…",
  save: "저장",
  saveHint: "고친 값을 이 PC 의 사용자 폴더에 저장합니다. 원본 파일은 바뀌지 않습니다. (Ctrl+S)",
  discard: "수정 버리기",
  discardHint: "저장하지 않은 수정을 버립니다.",
  confirmDiscard: (name: string, count: number) => `${name} 에서 저장하지 않은 값 ${count}개를 버릴까요?`,
  revert: "원본으로 되돌리기",
  revertTable: (name: string) => `${name} 을(를) 원본으로 되돌리기`,
  revertHint: "고친 표를 지웁니다. 다음 「계산」부터 원본을 읽습니다.",
  confirmRevert: (name: string) =>
    `${name} 의 고친 표를 지우고 원본으로 되돌릴까요? 저장하지 않은 수정도 버립니다. 이 동작은 취소할 수 없습니다.`,
  filters: "필터",
  fitColumns: "모든 열의 폭을 내용에 맞춥니다. 열 하나만 맞추려면 이름 오른쪽의 경계를 두 번 누르세요.",

  // 표 위의 알림
  rows: (count: string) => `${count}행`,
  shownRows: (shown: string, all: string) => `${all}행 가운데 ${shown}행`,
  valueColumns: (count: number) => `값 열 ${count}개`,
  editedTable: "고친 표",
  editedCells: (count: string) => `고친 값 ${count}개`,
  unsavedCells: (count: string) => `저장하지 않은 값 ${count}개`,
  editHelp: "값을 두 번 누르거나 Enter 를 누르면 고칩니다. 엑셀에서 복사한 값도 붙여 넣을 수 있습니다.",
  originalChangedNotice:
    "고친 뒤 원본이 바뀌었습니다. 계산은 고친 표를 읽습니다. 바뀐 원본을 쓰려면 「원본으로 되돌리기」를 누르세요.",
  originalMissingNotice: "원본이 실행 탭의 표 폴더에 없습니다. 계산은 고친 표를 읽습니다.",
  unsavedNotice: "「계산」은 저장한 값만 읽습니다. Ctrl+S 로 저장하세요.",
  savedNotice: "저장했습니다. 「계산」을 누르면 저장한 값으로 계산합니다.",

  // 표
  selectAll: "표 전체 고르기",
  selectAllHint: "표 전체를 고릅니다 (Ctrl+A). 이때 열의 경계를 두 번 누르면 모든 열의 폭을 맞춥니다.",
  columnHint: (name: string, kind: string) => `${name} (${kind}). 누르면 정렬합니다.`,
  kinds: { key: "키 열, 고칠 수 없음", integer: "정수", number: "숫자", text: "글자", other: "고칠 수 없는 형식" },
  ascending: "오름차순",
  descending: "내림차순",
  resizeHint: "끌면 폭을 바꿉니다. 두 번 누르면 내용에 맞춥니다.",
  filterHelp: "숫자 열: 3, 1..5, >=3, !=0\n글자 열: abc 는 abc 가 든 값, =abc 는 abc 와 같은 값",
  filterOf: (column: string) => `${column} 필터`,
  contains: "포함",
  editedCell: (text: string) => `${text} (고친 값)`,
  unsavedCell: (text: string) => `${text} (저장하지 않은 값)`,
};

const en: typeof ko = {
  none: "none",
  close: "Close",
  original: "Original",
  unsaved: "Unsaved",
  staleMark: "Original changed",

  tableList: "Table list",
  tables: "Tables",
  editsFolderHint: "Opens the folder of edited tables and applies edited tables to the originals.",
  reload: "Reload list",
  collapseAll: "Collapse all",
  findTable: "Find a table",
  listFailed: (message) => `Could not read the table list. ${message}`,
  noFolders: "Enter table folders (table_dirs) on the Run tab to view and edit their tables.",
  openRunTab: "Open Run tab",
  noMatch: "No table has this name.",
  noTables: "No tables.",
  editedTables: "Edited tables",
  editedTablesHint: (folder) =>
    "Edited tables are saved in your user folder on this PC. The original file changes only when you press Apply to " +
    `original.\n${folder}`,
  variableTables: (variable) => `Tables of this variable · ${variable}`,
  variableTablesHint:
    "Tables named in this variable's code, and tables this variable read in the last compute.\n" +
    "A table whose name is decided at run time appears after a compute, and only if that compute read it.",
  noVariableTables: "No table is named in the code or was read in the last compute.",
  inCode: "Named in the code",
  readInCompute: "Read by this variable in the last compute",
  hasUnsaved: "Has unsaved edits",
  usedInCompute: "Computes read the edited table",
  originalChanged: "The original changed after the edit",
  originalMissing: "The original is not in the table folders",
  readMark: "read",
  editedMark: "edited",

  editsFolder: "Edited tables folder",
  openFolder: "Open folder",
  copyPath: "Copy path",
  copied: "Copied",
  copyFailed: "Could not copy",
  folderOnServer:
    "The board server runs on another PC, so the folder cannot be opened here. Copy the path and open it on the " +
    "server PC.",
  noEditedTables: "No edited tables. Edit values on the Table tab and save to see them here.",
  backupsNote: "The original before each apply is copied to a time-stamped folder under backups in this folder.",

  apply: "Apply to original",
  applyHint:
    "Overwrites the original file with the edited table. The previous original is kept in the backup folder, and the " +
    "edited table is deleted.",
  saveBeforeApply: "There are unsaved edits. Save first.",
  nothingToApply: "There is no saved edited table.",
  confirmApply: (name) => `Overwrite the original file with the edited table of ${name}?`,
  applyExplained:
    "The previous original is kept in the backup folder, and the edited table is deleted. Computes read the original " +
    "from then on.",
  originalChangedWarning:
    "The original changed after the edit. If you overwrite it, the changed original remains only in the backup.",
  confirmApplyAnyway: "Overwrite the original with the edited table anyway?",
  applied: (backup) => `Applied to the original. Previous original: ${backup}`,
  cannotApply: (reason) => `Cannot apply to the original. ${reason}`,

  pickTable: "Choose a table in the table list on the left (Alt+3)",
  readingTable: "Reading the table…",
  save: "Save",
  saveHint: "Saves the edited values in your user folder on this PC. The original file does not change. (Ctrl+S)",
  discard: "Discard edits",
  discardHint: "Discards unsaved edits.",
  confirmDiscard: (name, count) => `Discard ${count} unsaved values in ${name}?`,
  revert: "Revert to original",
  revertTable: (name) => `Revert ${name} to original`,
  revertHint: "Deletes the edited table. Computes read the original from then on.",
  confirmRevert: (name) =>
    `Delete the edited table of ${name} and go back to the original? Unsaved edits are also discarded, and this ` +
    "cannot be undone.",
  filters: "Filters",
  fitColumns: "Fits all column widths to the content. Double-click the border right of a name to fit one column.",

  rows: (count) => `${count} rows`,
  shownRows: (shown, all) => `${shown} of ${all} rows`,
  valueColumns: (count) => `${count} value columns`,
  editedTable: "edited table",
  editedCells: (count) => `${count} edited values`,
  unsavedCells: (count) => `${count} unsaved values`,
  editHelp: "Double-click a value or press Enter to edit it. You can also paste values copied from Excel.",
  originalChangedNotice:
    "The original changed after the edit. Computes read the edited table. Press Revert to original to use the " +
    "changed original.",
  originalMissingNotice: "The original is not in the table folders on the Run tab. Computes read the edited table.",
  unsavedNotice: "Computes read only saved values. Save with Ctrl+S.",
  savedNotice: "Saved. Press Compute to compute with the saved values.",

  selectAll: "Select the whole table",
  selectAllHint: "Selects the whole table (Ctrl+A). Double-click a column border then to fit all column widths.",
  columnHint: (name, kind) => `${name} (${kind}). Click to sort.`,
  kinds: { key: "key column, not editable", integer: "integer", number: "number", text: "text", other: "not editable" },
  ascending: "Ascending",
  descending: "Descending",
  resizeHint: "Drag to change the width. Double-click to fit the content.",
  filterHelp:
    "Number columns: 3, 1..5, >=3, !=0\nText columns: abc matches values containing abc, =abc matches abc exactly",
  filterOf: (column) => `Filter ${column}`,
  contains: "contains",
  editedCell: (text) => `${text} (edited)`,
  unsavedCell: (text) => `${text} (unsaved)`,
};

export const TABLE = { ko, en };
