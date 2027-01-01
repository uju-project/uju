import type { Messages } from "@uju/board-ui/i18n";
import type { AdminState } from "@/api/types";

/** 관리자가 노드에 정하는 상태입니다. */
export const ADMIN_STATES: Messages<{ value: AdminState; label: string }[]> = {
  ko: [
    { value: "online", label: "온라인" },
    { value: "draining", label: "드레인" },
    { value: "offline", label: "오프라인" },
  ],
  en: [
    { value: "online", label: "Online" },
    { value: "draining", label: "Drain" },
    { value: "offline", label: "Offline" },
  ],
};
