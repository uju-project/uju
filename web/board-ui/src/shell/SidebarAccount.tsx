import { useState } from "react";
import type { ReactNode } from "react";
import { Info, SlidersHorizontal } from "lucide-react";
import { useMessages } from "../lib/i18n";
import type { Lang } from "../lib/i18n";
import { AccountButton, splitAccount } from "./AccountButton";
import { useSidebarCollapsed } from "./AppSidebar";
import { Facts, LanguageSetting, SettingsDialog, ThemeSetting } from "./SettingsDialog";
import type { SettingsSectionItem } from "./SettingsDialog";

const ko = { general: "일반", about: "정보", account: "계정", unknown: "알 수 없음", address: "주소" };
const en: typeof ko = {
  general: "General",
  about: "About",
  account: "Account",
  unknown: "Unknown",
  address: "Address",
};
const MESSAGES = { ko, en };

interface SettingsContent {
  /** 서버가 오류 문장을 적는 언어입니다. 서버의 문장을 보이지 않는 화면은 생략합니다. */
  serverLang?: Lang;
  /** 일반 갈래에서 테마와 언어 아래에 더하는 앱의 설정입니다. */
  general?: ReactNode;
  /** 정보 갈래에 더하는 줄입니다(버전). */
  about?: [string, ReactNode][];
  /** 일반과 정보 사이에 넣는 앱만의 갈래입니다. */
  sections?: SettingsSectionItem<string>[];
}

/** 어느 앱에나 있는 갈래(일반, 정보)를 채운 설정 창입니다. 주소는 정보 갈래의 마지막 줄에 적습니다. */
function AppSettings({
  section,
  onSection,
  serverLang,
  general,
  about = [],
  sections = [],
}: SettingsContent & { section: string; onSection: (section: string | null) => void }) {
  const t = useMessages(MESSAGES);
  return (
    <SettingsDialog
      section={section}
      onSection={onSection}
      onClose={() => onSection(null)}
      sections={[
        {
          key: "general",
          label: t.general,
          icon: <SlidersHorizontal />,
          content: (
            <>
              <ThemeSetting />
              <LanguageSetting serverLang={serverLang} />
              {general}
            </>
          ),
        },
        ...sections,
        {
          key: "about",
          label: t.about,
          icon: <Info />,
          content: <Facts rows={[...about, [t.address, new URL(".", document.baseURI).href]]} />,
        },
      ]}
    />
  );
}

/**
 * 사이드바 맨 아래에 두는 계정 버튼과 설정 창입니다(`AppSidebar` 의 `footer`).
 *
 * 버튼을 누르면 설정 창을 엽니다. 일반 갈래에는 테마와 언어가 있고, 앱이 `general` 로 제 설정을 더합니다. 정보 갈래에는
 * 계정과 주소가 있고, 앱이 `about` 으로 버전 같은 줄을 더합니다. 앱에만 있는 갈래는 `sections` 로 사이에 넣습니다.
 */
export function SidebarAccount({
  account,
  detail,
  alert,
  about = [],
  ...content
}: SettingsContent & {
  /** 화면을 연 계정입니다. 모르면 null 입니다. */
  account: string | null;
  /** 이름 아래에 적는 한 줄입니다. 생략하면 계정의 도메인입니다. */
  detail?: string;
  alert?: boolean;
}) {
  const t = useMessages(MESSAGES);
  const [section, setSection] = useState<string | null>(null);
  const collapsed = useSidebarCollapsed();
  return (
    <>
      <AccountButton
        account={account}
        detail={detail ?? (account ? splitAccount(account).domain || undefined : undefined)}
        collapsed={collapsed}
        alert={alert}
        onOpen={() => setSection("general")}
      />
      {section && (
        <AppSettings
          {...content}
          section={section}
          onSection={setSection}
          about={[[t.account, account ?? t.unknown], ...about]}
        />
      )}
    </>
  );
}
