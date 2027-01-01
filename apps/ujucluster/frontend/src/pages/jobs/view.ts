import { PANEL_MIN_WIDTH } from "@/components/SidePanel";
import { stored } from "@/lib/stored";
import { DEFAULT_COLUMNS, JOB_COLUMNS } from "./columns";

export interface JobsView {
  /** 보이는 컬럼의 키입니다. 표에는 `JOB_COLUMNS` 의 순서로 그립니다. */
  columns: string[];
  sort: { key: string; desc: boolean };
  /** 내 작업만 볼지, 모든 사람의 작업을 볼지입니다. */
  scope: "mine" | "all";
  panelWidth: number;
  panelWide: boolean;
}

/** 작업 화면의 컬럼, 정렬, 범위, 패널 크기입니다. 이 브라우저에 저장합니다. */
export const jobsView = stored<JobsView>("ujucluster.jobs.view.1", (saved) => {
  const known = (key: string) => JOB_COLUMNS.some((column) => column.key === key);
  return {
    columns: Array.isArray(saved.columns) ? saved.columns.filter(known) : DEFAULT_COLUMNS,
    sort: saved.sort && known(saved.sort.key) ? saved.sort : { key: "id", desc: true },
    scope: saved.scope === "all" ? "all" : "mine",
    panelWidth: Math.max(PANEL_MIN_WIDTH, Number(saved.panelWidth) || 560),
    panelWide: saved.panelWide === true,
  };
});
