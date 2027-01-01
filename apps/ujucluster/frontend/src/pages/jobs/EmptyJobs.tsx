import { Plus, X } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { Muted } from "@/components/Page";
import { Button } from "@/components/ui/button";
import { COMMON } from "@/lib/messages";
import { go, NEW_JOB } from "@/lib/route";

const ko = {
  noMatch: "조건에 맞는 작업이 없습니다.",
  showAll: "검색과 필터 지우기",
  noneMine: "아직 제출한 작업이 없습니다.",
  none: "제출된 작업이 없습니다.",
};
const en: typeof ko = {
  noMatch: "No job matches.",
  showAll: "Clear search and filter",
  noneMine: "You have not submitted a job yet.",
  none: "No job has been submitted.",
};
const MESSAGES = { ko, en };

interface EmptyJobsProps {
  /** 작업은 있지만 검색과 필터에 맞는 것이 없는지입니다. */
  filtered: boolean;
  mine: boolean;
  onShowAll: () => void;
}

/** 목록에 보일 작업이 없을 때의 안내입니다. */
export function EmptyJobs({ filtered, mine, onShowAll }: EmptyJobsProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  return (
    <div className="flex flex-col items-start gap-3 px-4 py-10 sm:px-6">
      <Muted>{filtered ? t.noMatch : mine ? t.noneMine : t.none}</Muted>
      {filtered ? (
        <Button variant="outline" onClick={onShowAll}>
          <X /> {t.showAll}
        </Button>
      ) : (
        <Button onClick={() => go(NEW_JOB)}>
          <Plus /> {common.newJob}
        </Button>
      )}
    </div>
  );
}
