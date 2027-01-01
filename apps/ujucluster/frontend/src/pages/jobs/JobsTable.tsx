import { type KeyboardEvent, type MouseEvent, useEffect, useRef } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import type { Job } from "@/api/types";
import type { Point } from "@/components/Menu";
import { Checkbox } from "@/components/ui/checkbox";
import type { Selection } from "@/hooks/useSelection";
import { columnLabel, type JobColumn } from "./columns";
import { jobsView } from "./view";

const ko = {
  pickAll: "보이는 작업 모두 선택",
  sortBy: (label: string) => `${label} 순으로 정렬`,
  pick: (id: number) => `작업 ${id} 선택`,
};
const en: typeof ko = {
  pickAll: "Select all shown jobs",
  sortBy: (label) => `Sort by ${label}`,
  pick: (id) => `Select job ${id}`,
};
const MESSAGES = { ko, en };

/** 줄을 누른 방식입니다. 그냥 누르면 열고, Ctrl(⌘) 이면 하나씩 고르고, Shift 면 범위를 고릅니다. */
export type PickMode = "open" | "toggle" | "range";

const modeOf = (event: MouseEvent): PickMode =>
  event.shiftKey ? "range" : event.ctrlKey || event.metaKey ? "toggle" : "open";

interface JobsTableProps {
  rows: Job[];
  columns: JobColumn[];
  selection: Selection<number>;
  /** 오른쪽 패널에 연 작업입니다. */
  openId: number | null;
  /** 오른쪽 클릭으로 연 메뉴가 적용될 작업입니다. 줄에 테두리를 그립니다. */
  menuIds: number[];
  /** `from` 은 범위의 시작을 정하지 않았을 때 시작으로 쓰는 작업입니다. */
  onPick: (job: Job, mode: PickMode, from?: Job) => void;
  onMenu: (job: Job, at: Point) => void;
}

/**
 * 작업의 표입니다. 줄에 포커스가 있으면 위아래 화살표로 줄을 옮기고, Shift 를 함께 누르면 범위를 고릅니다. Enter 는
 * 작업을 열고 Space 는 고릅니다.
 */
export function JobsTable({ rows, columns, selection, openId, menuIds, onPick, onMenu }: JobsTableProps) {
  const t = useMessages(MESSAGES);
  const body = useRef<HTMLTableSectionElement>(null);
  const pickedCount = rows.filter((job) => selection.picked.has(job.id)).length;

  useEffect(() => {
    body.current?.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
  }, [openId]);

  const onRowClick = (job: Job, event: MouseEvent) => {
    if (!(event.target as HTMLElement).closest("label")) onPick(job, modeOf(event));
  };
  const onRowKey = (job: Job, index: number, event: KeyboardEvent) => {
    if (event.target !== event.currentTarget) return;
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step) {
      const next = rows[index + step];
      if (next) {
        (body.current?.children[index + step] as HTMLElement).focus();
        if (event.shiftKey) onPick(next, "range", job);
        else if (openId !== null) onPick(next, "open");
        else selection.anchorAt(next.id);
      }
    } else if (event.key === "Enter") onPick(job, "open");
    else if (event.key === " ") onPick(job, "toggle");
    else return;
    event.preventDefault();
  };

  return (
    <table className="w-full border-collapse text-ui">
      <thead
        className={cn(
          "sticky top-0 z-10 bg-background text-left text-meta text-muted-foreground",
          "shadow-[inset_0_-1px_0_hsl(var(--border))]",
        )}
      >
        <tr>
          <th className="w-11 py-2.5 pl-4 pr-2 sm:pl-6">
            <Checkbox
              aria-label={t.pickAll}
              className="align-middle"
              checked={pickedCount === rows.length}
              partial={pickedCount > 0 && pickedCount < rows.length}
              onChange={(all) => selection.pick(all ? rows.map((job) => job.id) : [])}
            />
          </th>
          {columns.map((column) => (
            <HeaderCell key={column.key} column={column} />
          ))}
        </tr>
      </thead>
      <tbody ref={body}>
        {rows.map((job, index) => {
          const picked = selection.picked.has(job.id);
          const open = job.id === openId;
          return (
            <tr
              key={job.id}
              tabIndex={0}
              aria-selected={picked}
              aria-current={open || undefined}
              className={cn(
                // scroll-mt 만큼 띄워야 scrollIntoView 로 옮긴 줄이 머리글에 가려지지 않습니다.
                "scroll-mt-10 cursor-pointer border-b border-border focus-inset",
                open ? "bg-primary/[0.08]" : picked ? "bg-primary/5" : "hover:bg-accent/50",
                menuIds.includes(job.id) && "shadow-[inset_0_0_0_1px_hsl(var(--ring))]",
              )}
              onMouseDown={(event) => {
                // Shift 를 누른 채 클릭하면 브라우저가 글자를 선택합니다.
                if (event.shiftKey) event.preventDefault();
              }}
              onClick={(event) => onRowClick(job, event)}
              onKeyDown={(event) => onRowKey(job, index, event)}
              onContextMenu={(event) => {
                event.preventDefault();
                onMenu(job, { x: event.clientX, y: event.clientY });
              }}
            >
              <td className={cn("py-2.5 pl-4 pr-2 sm:pl-6", open && "shadow-[inset_3px_0_0_hsl(var(--primary))]")}>
                <Checkbox
                  aria-label={t.pick(job.id)}
                  className="align-middle"
                  checked={picked}
                  onChange={() => undefined}
                  onClick={(event) => onPick(job, event.shiftKey ? "range" : "toggle")}
                />
              </td>
              {columns.map((column) => (
                <td key={column.key} className={cn("whitespace-nowrap px-2 py-2.5", column.className)}>
                  {column.cell(job)}
                </td>
              ))}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

/** 누르면 그 컬럼으로 정렬하는 머리글입니다. */
function HeaderCell({ column }: { column: JobColumn }) {
  const t = useMessages(MESSAGES);
  const { sort } = jobsView.use();
  const active = sort.key === column.key;
  const label = columnLabel(column);
  // 처음 누르면 큰 값과 최근 시각이 위에 오게 하고, 이름만 가나다순으로 시작합니다.
  const next = { key: column.key, desc: active ? !sort.desc : column.key !== "name" };
  const Arrow = sort.desc ? ArrowDown : ArrowUp;
  return (
    <th
      className="whitespace-nowrap px-2 py-2.5 font-medium"
      aria-sort={active ? (sort.desc ? "descending" : "ascending") : undefined}
    >
      <button
        type="button"
        className={cn("inline-flex items-center gap-1 rounded hover:text-foreground", active && "text-foreground")}
        title={t.sortBy(label)}
        onClick={() => jobsView.set({ sort: next })}
      >
        {label}
        {active && <Arrow className="h-3 w-3" />}
      </button>
    </th>
  );
}
