import { useEffect, useRef } from "react";
import { useMessages } from "@uju/board-ui/i18n";
import type { Job, JobState, Me } from "@/api/types";
import { useToast } from "@/components/Toast";
import { isEnded, isMine, jobTitle } from "@/lib/jobs";
import { stateLabel } from "@/lib/messages";
import { prefs } from "@/lib/prefs";
import { go, jobPath } from "@/lib/route";

const ko = { view: "보기", title: (count: number) => `진행 중 ${count} · ujucluster` };
const en: typeof ko = { view: "View", title: (count) => `${count} active · ujucluster` };
const MESSAGES = { ko, en };

/** 다른 탭을 보는 동안에도 알 수 있도록, 진행 중인 내 작업의 수를 탭 제목에 적고 끝난 내 작업을 화면에 알립니다. */
export function useFinishNotices(jobs: Job[] | undefined, me: Me) {
  const t = useMessages(MESSAGES);
  const toast = useToast();
  const { finishNotices } = prefs.use();
  const before = useRef(new Map<number, JobState>());
  useEffect(() => {
    if (!jobs) return;
    const mine = jobs.filter((job) => isMine(job, me));
    const active = mine.filter((job) => !isEnded(job.state)).length;
    document.title = active > 0 ? t.title(active) : "ujucluster";
    for (const job of mine) {
      const previous = before.current.get(job.id);
      const finished = previous !== undefined && !isEnded(previous) && isEnded(job.state);
      // 취소한 작업은 취소 버튼의 결과로 이미 알렸습니다.
      if (!finishNotices || !finished || job.state === "canceled") continue;
      toast(`${jobTitle(job)}: ${stateLabel(job.state)}`, {
        error: job.state === "failed",
        // 실패한 작업은 사용자가 다시 실행해야 하므로 알림을 닫을 때까지 남깁니다.
        sticky: job.state !== "finished",
        action: { label: t.view, onClick: () => go(jobPath(job.id)) },
      });
    }
    before.current = new Map(mine.map((job) => [job.id, job.state]));
  }, [jobs, me, toast, finishNotices, t]);
  useEffect(
    () => () => {
      document.title = "ujucluster";
    },
    [],
  );
}
