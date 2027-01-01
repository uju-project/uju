import { lazy, Suspense } from "react";
import { WrapText } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { IconButton } from "@/components/ui/icon-button";
import { VariableKindIcon } from "@/components/VariableKindIcon";
import { useSource, useVariableMap } from "@/hooks/queries";
import { APP } from "@/lib/messages";
import { useVariable } from "@/store/useBoardStore";
import { useLayoutStore } from "@/store/useLayoutStore";

// 문법 강조 라이브러리가 커서 코드 탭을 처음 열 때 받습니다.
const SourceView = lazy(() => import("./SourceView"));

/** 가운데 패널의 코드 탭입니다. 고른 변수의 소스를 보입니다. */
export function CodePanel() {
  const t = useMessages(APP);
  const name = useVariable();
  const variable = useVariableMap().get(name ?? "");
  const { data: definition } = useSource(name);
  const { codeWrap, toggleCodeWrap } = useLayoutStore();
  if (!name) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-muted-foreground">{t.pickVariableForCode}</div>
    );
  }
  const loading = <div className="p-4 text-muted-foreground">{t.loading}</div>;
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="ide-panel-header gap-2 px-3">
        <VariableKindIcon variable={variable} />
        <span className="truncate font-semibold">{name}</span>
        {definition && (
          <span className="min-w-0 truncate text-meta text-muted-foreground">
            {definition.class_name} · {definition.module}:{definition.start_line}
          </span>
        )}
        <IconButton label={t.wrap} pressed={codeWrap} className="ml-auto" onClick={toggleCodeWrap}>
          <WrapText />
        </IconButton>
      </div>
      <div className="min-h-0 flex-1">
        {definition ? (
          <Suspense fallback={loading}>
            <SourceView definition={definition} />
          </Suspense>
        ) : (
          loading
        )}
      </div>
    </div>
  );
}
