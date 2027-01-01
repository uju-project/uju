import { useState } from "react";
import { Info, SlidersHorizontal } from "lucide-react";
import { AccountButton, splitAccount } from "@uju/board-ui/AccountButton";
import { useMessages } from "@uju/board-ui/i18n";
import { Facts, LanguageSetting, Setting, Switch, ThemeSetting } from "@uju/board-ui/settings";
import { SettingsDialog } from "@uju/board-ui/SettingsDialog";
import { useThemeMode } from "@uju/board-ui/theme";
import { useMe } from "@/hooks/queries";
import { APP } from "@/lib/messages";
import { useLayoutStore } from "@/store/useLayoutStore";

/** index.html 도 이 키로 테마를 읽습니다. */
const THEME_KEY = "ujuboard.theme";

/** 사이드바 맨 아래의 계정 버튼과, 그 버튼이 여는 설정 창입니다. */
export function AccountSettings({ collapsed }: { collapsed: boolean }) {
  const t = useMessages(APP);
  const { data: me } = useMe();
  const [theme, setTheme] = useThemeMode(THEME_KEY);
  const codeWrap = useLayoutStore((state) => state.codeWrap);
  const toggleCodeWrap = useLayoutStore((state) => state.toggleCodeWrap);
  const [section, setSection] = useState<"general" | "about" | null>(null);

  const account = me?.account ?? null;
  const general = (
    <>
      <ThemeSetting mode={theme} onMode={setTheme} />
      <LanguageSetting />
      <Setting label={t.codeWrap} hint={t.codeWrapHint}>
        <Switch label={t.codeWrap} checked={codeWrap} onChange={toggleCodeWrap} />
      </Setting>
    </>
  );
  const facts: [string, string][] = [
    [t.account, account ?? t.unknown],
    [t.version, me?.version ?? t.unknown],
    [t.address, new URL(".", document.baseURI).href],
  ];
  return (
    <>
      <AccountButton
        account={account}
        detail={(account && splitAccount(account).domain) || undefined}
        collapsed={collapsed}
        onOpen={() => setSection("general")}
      />
      {section && (
        <SettingsDialog
          section={section}
          onSection={setSection}
          onClose={() => setSection(null)}
          sections={[
            { key: "general", label: t.general, icon: <SlidersHorizontal />, content: general },
            { key: "about", label: t.about, icon: <Info />, content: <Facts rows={facts} /> },
          ]}
        />
      )}
    </>
  );
}
