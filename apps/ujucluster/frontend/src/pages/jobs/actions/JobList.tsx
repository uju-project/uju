import type { Job } from "@/api/types";

/** 확인 창에 보이는 작업의 목록입니다. 오른쪽에 작업마다의 설명(`note`)을 적습니다. */
export function JobList({ rows }: { rows: { job: Job; note: string }[] }) {
  return (
    <ul className="flex max-h-48 flex-col gap-1 overflow-y-auto rounded-md border border-border bg-background p-2">
      {rows.map(({ job, note }) => (
        <li key={job.id} className="flex min-w-0 items-baseline gap-2">
          <span className="shrink-0 tabular-nums text-muted-foreground">{job.id}</span>
          <span className="min-w-0 truncate font-medium">{job.name}</span>
          <span className="min-w-0 flex-1 truncate text-right text-meta text-muted-foreground">{note}</span>
        </li>
      ))}
    </ul>
  );
}
