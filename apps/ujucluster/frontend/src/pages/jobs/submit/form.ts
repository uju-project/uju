import type { Job, SubmitBody } from "@/api/types";
import { PRIORITIES } from "@/lib/jobs";
import { defaultOutDir } from "@/lib/paths";
import { stored } from "@/lib/stored";

/** 수를 적는 필드입니다. 지우고 다시 적는 동안에는 빈칸이므로 폼에서는 글자로 다룹니다. */
type Count = "node_count" | "pieces" | "jobs";

export type Form = Omit<SubmitBody, Count> & Record<Count, string>;

export function toBody(form: Form): SubmitBody {
  return {
    ...form,
    work_dir: form.work_dir.trim(),
    out_dir: form.out_dir.trim(),
    name: form.name.trim(),
    node_count: Number(form.node_count),
    pieces: Number(form.pieces),
    jobs: Number(form.jobs),
  };
}

// =============================================================================
// 처음 값
// =============================================================================

type Defaults = Pick<Form, Count | "priority" | "merge" | "notify">;

/** 지난번에 제출한 배정 값입니다. 새 작업은 이 값에서 시작합니다. */
export const defaults = stored<Defaults>("ujucluster.submit.defaults.1", (saved) => ({
  node_count: countText(saved.node_count, "2"),
  pieces: countText(saved.pieces, "0"),
  jobs: countText(saved.jobs, "0"),
  priority: PRIORITIES.find((priority) => priority === saved.priority) ?? "Normal",
  merge: saved.merge !== false,
  notify: saved.notify === true,
}));

function countText(saved: string | undefined, fallback: string): string {
  return saved && /^\d+$/.test(saved) ? saved : fallback;
}

export function saveDefaults({ node_count, pieces, jobs, priority, merge, notify }: Form) {
  defaults.set({ node_count, pieces, jobs, priority, merge, notify });
}

export const newForm = (values: Defaults): Form => ({
  ...values,
  work_dir: "",
  out_dir: "",
  name: "",
  nodes: [],
  force: false,
});

/** 이미 있는 작업의 설정을 채운 폼입니다. */
export const formOf = (job: Job): Form => ({
  work_dir: job.work_dir,
  // 산출물 폴더가 기본 폴더이면 비웁니다. 그래야 작업 폴더를 고칠 때 산출물 폴더도 따라 바뀝니다.
  out_dir: job.out_dir === defaultOutDir(job.work_dir) ? "" : job.out_dir,
  name: job.name,
  node_count: String(job.node_count),
  nodes: job.nodes,
  pieces: String(job.pieces),
  jobs: String(job.jobs ?? 0),
  priority: job.priority,
  merge: job.merge,
  notify: job.notify,
  force: false,
});

/**
 * 제출하지 않은 폼입니다. 패널을 닫았다가 다시 열어도 적던 값이 남습니다. 키는 설정을 채워 온 작업의 번호이고, 새
 * 작업은 `null` 입니다. 이 탭을 닫으면 사라집니다.
 */
export const drafts = new Map<number | null, Form>();
