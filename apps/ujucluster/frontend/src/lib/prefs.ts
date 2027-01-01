import { stored } from "@/lib/stored";

export interface Prefs {
  /** 사이드바를 접었는지입니다. */
  sidebarCollapsed: boolean;
  /** 내 작업이 끝나면 화면에 알릴지입니다. */
  finishNotices: boolean;
}

/** 이 브라우저에 두는 사용자의 설정입니다. */
export const prefs = stored<Prefs>("ujucluster.prefs.1", (saved) => ({
  sidebarCollapsed: saved.sidebarCollapsed === true,
  finishNotices: saved.finishNotices !== false,
}));
