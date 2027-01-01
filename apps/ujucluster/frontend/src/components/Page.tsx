import type { ReactNode } from "react";
import { cx, Notice, PageBody, PageHeader, useMessages } from "@uju/board-ui";
import { COMMON } from "@/lib/messages";

interface PageProps {
  title: string;
  /** 제목 오른쪽의 버튼입니다. */
  actions?: ReactNode;
  children: ReactNode;
}

/** 통째로 스크롤하는 화면입니다. 제목 줄은 스크롤해도 위에 남습니다. */
export function Page({ title, actions, children }: PageProps) {
  return (
    <div className="h-full overflow-y-auto">
      <PageHeader title={title} actions={actions} />
      <PageBody className="flex flex-col gap-4">{children}</PageBody>
    </div>
  );
}

export function Muted({ children, className }: { children: ReactNode; className?: string }) {
  return <p className={cx("text-sm text-ink-muted", className)}>{children}</p>;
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
