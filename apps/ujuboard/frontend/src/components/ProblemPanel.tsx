import { useEffect, useRef, useState } from "react";
import { ChevronRight, ExternalLink } from "lucide-react";
import { cx, useMessages } from "@uju/board-ui";
import type { Problem, ProblemLocation } from "@/api/types";
import { APP } from "@/lib/messages";
import { useBoardStore } from "@/store/useBoardStore";

/**
 * 모델 코드를 읽거나 계산하다 실패한 이유입니다. 실패한 단계, 오류 메시지, 모델 코드의 위치를 보입니다.
 *
 * 위치는 실패한 줄을 맨 위에 두고, 그 줄을 부른 곳을 차례로 보입니다.
 */
export function ProblemPanel({ problem }: { problem: Problem }) {
  const t = useMessages(APP);
  const locations = [...problem.locations].reverse();
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // 실행 탭에서는 「계산」 버튼 아래에 있어, 새 문제가 스크롤 영역 밖에 나타날 수 있습니다.
    panel.current!.scrollIntoView({ block: "nearest" });
  }, [problem]);
  return (
    <div ref={panel} className="rounded-lg bg-danger/10">
      <div className="px-3 pt-2.5 font-semibold text-danger">{t.problemAt(problem.stage)}</div>
      <div className="space-y-2 px-3 pb-3 pt-1.5">
        <pre className="whitespace-pre-wrap break-words font-mono text-xs">
          <span className="font-semibold text-danger">{problem.kind}</span>
          {problem.message && `: ${problem.message}`}
        </pre>
        {locations.length === 0 && <p className="text-xs text-ink-muted">{t.noLocation}</p>}
        <ol className="space-y-1.5">
          {locations.map((location, index) => (
            <Location key={index} location={location} failed={index === 0} />
          ))}
        </ol>
        {problem.traceback && <Traceback text={problem.traceback} />}
      </div>
    </div>
  );
}

/** 모델 코드의 줄 하나입니다. 함수가 그래프의 변수이면 이름을 눌러 그 변수를 엽니다. */
function Location({ location, failed }: { location: ProblemLocation; failed: boolean }) {
  const t = useMessages(APP);
  const selectVariable = useBoardStore((state) => state.selectVariable);
  const { variable } = location;
  return (
    <li className={cx("rounded-md bg-surface px-2.5 py-2 shadow-card", !failed && "opacity-80")}>
      <div className="flex items-center justify-between gap-2">
        <span className="min-w-0 truncate font-mono text-xs" title={location.path}>
          {location.file}:{location.line}
        </span>
        <a
          href={vscodeUrl(location)}
          className={cx(
            "flex shrink-0 items-center gap-1 rounded-sm px-1.5 py-0.5 text-xs text-ink-muted hover:bg-tray",
            "hover:text-ink",
          )}
          title={t.openInVsCode}
        >
          <ExternalLink className="size-3" />
          VS Code
        </a>
      </div>
      {location.function && (
        <div className="mt-0.5 flex gap-1.5 text-xs text-ink-muted">
          {variable ? (
            <button
              type="button"
              className="font-mono text-primary hover:underline"
              onClick={() => selectVariable(variable)}
              title={t.openVariable}
            >
              {variable}
            </button>
          ) : (
            <span className="font-mono">{location.function}</span>
          )}
          {failed ? t.failedHere : t.calledHere}
        </div>
      )}
      {location.code && <pre className="mt-1 overflow-x-auto font-mono text-xs">{location.code}</pre>}
    </li>
  );
}

function Traceback({ text }: { text: string }) {
  const t = useMessages(APP);
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        type="button"
        aria-expanded={open}
        className="flex items-center gap-1 text-xs text-ink-muted hover:text-ink"
        onClick={() => setOpen(!open)}
      >
        <ChevronRight className={cx("size-3 transition-transform", open && "rotate-90")} />
        {t.fullTraceback}
      </button>
      {open && (
        <pre
          className={cx(
            "mt-1 max-h-72 overflow-auto rounded-md bg-surface p-2.5 shadow-card",
            "font-mono text-[11px] leading-snug",
          )}
        >
          {text}
        </pre>
      )}
    </div>
  );
}

/** VS Code 가 파일을 그 줄에서 여는 주소입니다. Windows 경로의 `\` 는 `/` 로 바꿉니다. */
function vscodeUrl({ path, line }: ProblemLocation): string {
  const file = path.replace(/\\/g, "/");
  return `vscode://file${file.startsWith("/") ? "" : "/"}${encodeURI(file)}:${line}`;
}
