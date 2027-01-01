import { Setting, SidebarAccount, Switch, useMessages } from "@uju/board-ui";
import { useMe } from "@/hooks/queries";
import { APP } from "@/lib/messages";
import { useLayoutStore } from "@/store/useLayoutStore";

/** 사이드바 맨 아래의 계정 버튼과, 그 버튼이 여는 설정 창입니다. 테마와 언어 아래에 코드의 줄바꿈을 둡니다. */
export function AccountSettings() {
  const t = useMessages(APP);
  const { data: me } = useMe();
  const codeWrap = useLayoutStore((state) => state.codeWrap);
  const toggleCodeWrap = useLayoutStore((state) => state.toggleCodeWrap);
  return (
    <SidebarAccount
      account={me?.account ?? null}
      serverLang="en"
      general={
        <Setting label={t.codeWrap} hint={t.codeWrapHint}>
          <Switch label={t.codeWrap} checked={codeWrap} onChange={toggleCodeWrap} />
        </Setting>
      }
      about={[[t.version, me?.version ?? t.unknown]]}
    />
  );
}
