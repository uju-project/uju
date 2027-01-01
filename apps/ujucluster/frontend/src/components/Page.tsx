import type { ReactNode } from "react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { COMMON } from "@/lib/messages";

interface PageProps {
  title: string;
  /** 제목 오른쪽의 버튼입니다. */
  actions?: ReactNode;
  children: ReactNode;
}

/** 통째로 스크롤하는 화면입니다. */
export function Page({ title, actions, children }: PageProps) {
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex w-full max-w-7xl flex-col gap-4 px-4 pb-8 sm:px-6">
        <div className="flex min-h-14 flex-wrap items-center justify-between gap-3">
          <h1 className="min-w-0 truncate text-xl font-semibold tracking-tight">{title}</h1>
          {actions}
        </div>
        {children}
      </div>
    </div>
  );
}

export function Muted({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cn("text-ui text-muted-foreground", className)}>{children}</p>;
}

/** 경고나 오류를 알리는 문단입니다. */
export function Notice({ tone, children }: { tone: "warning" | "danger"; children: ReactNode }) {
  return (
    <p
      role={tone === "danger" ? "alert" : undefined}
      className={cn(
        "whitespace-pre-wrap break-words rounded-lg px-3 py-2.5 text-ui",
        tone === "danger" ? "bg-destructive/10" : "bg-warning/10",
      )}
    >
      {children}
    </p>
  );
}

interface LoadableProps<T> {
  query: { data: T | undefined; error: Error | null };
  children: (data: T) => ReactNode;
}

/** 데이터를 읽은 뒤에 내용을 그립니다. 그 전에는 불러오는 중이거나 실패했다고 적습니다. */
export function Loadable<T>({ query, children }: LoadableProps<T>) {
  const t = useMessages(COMMON);
  if (query.data !== undefined) return children(query.data);
  if (query.error) return <Notice tone="danger">{t.loadFailed(query.error.message)}</Notice>;
  return <Muted className="p-4">{t.loading}</Muted>;
}
