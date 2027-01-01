import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Job } from "@/api/types";
import { groupOf, STATE_GROUPS, type StateGroup } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";

const ko = { filter: "상태로 거르기", all: "전체" };
const en: typeof ko = { filter: "Filter by state", all: "All" };
const MESSAGES = { ko, en };

interface GroupFilterProps {
  jobs: Job[];
  /** 고른 묶음입니다. 고르지 않았으면 `null` 이고 전부 보입니다. */
  chosen: StateGroup | null;
  onChoose: (group: StateGroup | null) => void;
}

/** 상태의 묶음마다 작업의 수를 적은 필터입니다. 고른 묶음을 다시 누르면 풀립니다. */
export function GroupFilter({ jobs, chosen, onChoose }: GroupFilterProps) {
  const t = useMessages(MESSAGES);
  const { groups } = useMessages(COMMON);
  const count = (group: StateGroup) => jobs.filter((job) => groupOf(job) === group).length;
  const shown = STATE_GROUPS.filter((group) => group === chosen || count(group) > 0);
  return (
    <div className="flex flex-wrap items-center gap-1.5 px-4 pb-3 pt-1 sm:px-6" role="group" aria-label={t.filter}>
      <Chip label={t.all} count={jobs.length} active={chosen === null} onClick={() => onChoose(null)} />
      {shown.map((group) => (
        <Chip
          key={group}
          label={groups[group]}
          count={count(group)}
          active={group === chosen}
          onClick={() => onChoose(group === chosen ? null : group)}
        />
      ))}
    </div>
  );
}

interface ChipProps {
  label: string;
  count: number;
  active: boolean;
  onClick: () => void;
}

function Chip({ label, count, active, onClick }: ChipProps) {
  return (
    <button
      type="button"
      aria-pressed={active}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[13px] leading-5 transition-colors",
        active
          ? "border-primary/40 bg-primary/10 font-medium text-primary"
          : "border-border text-muted-foreground hover:bg-accent hover:text-foreground",
      )}
      onClick={onClick}
    >
      {label} <span className="tabular-nums">{count}</span>
    </button>
  );
}
