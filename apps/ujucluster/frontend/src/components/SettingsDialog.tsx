import { useQueryClient } from "@tanstack/react-query";
import { Info, KeyRound, SlidersHorizontal } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { Facts, LanguageSetting, Setting, Switch, ThemeSetting } from "@uju/board-ui/settings";
import { SettingsDialog as Frame } from "@uju/board-ui/SettingsDialog";
import type { ThemeMode } from "@uju/board-ui/theme";
import { devUser, setDevUser } from "@/api/client";
import type { Me } from "@/api/types";
import { CredentialSettings } from "@/components/CredentialSettings";
import { Button } from "@/components/ui/button";
import type { SettingsSection } from "@/hooks/useSettings";
import { COMMON } from "@/lib/messages";
import { prefs } from "@/lib/prefs";

const ko = {
  general: "일반",
  credential: "자격 증명",
  about: "정보",
  finishNotices: "끝난 작업 알림",
  finishNoticesHint:
    "작업 화면을 열어 둔 동안 내 작업이 완료되거나 실패하면 화면 위쪽에 알립니다. 메일 알림은 작업을 제출할 때 " +
    "작업마다 고릅니다.",
  account: "계정",
  role: "권한",
  version: "ujucluster 버전",
  address: "조정자 주소",
  mail: "완료 메일",
  mailOn: "조정자가 보낼 수 있습니다",
  mailOff: "조정자에 메일 설정이 없습니다",
  cliBefore: "화면에서 하는 일은 명령으로도 합니다. 명령 목록은 터미널에서 ",
  cliAfter: " 로 봅니다.",
  devAccount: "개발 모드 계정",
  devAccountHint: "조정자가 개발 모드라서 계정을 직접 적어 들어왔습니다. 다른 계정으로 화면을 보려면 다시 적습니다.",
  switchAccount: "다른 계정으로 들어가기",
};
const en: typeof ko = {
  general: "General",
  credential: "Credential",
  about: "About",
  finishNotices: "Notice when a job ends",
  finishNoticesHint:
    "While the jobs screen is open, shows a notice at the top when a job of yours finishes or fails. Mail notices " +
    "are chosen per job when you submit.",
  account: "Account",
  role: "Role",
  version: "ujucluster version",
  address: "Coordinator address",
  mail: "Mail at the end",
  mailOn: "The coordinator can send mail",
  mailOff: "The coordinator has no mail settings",
  cliBefore: "Everything on this screen also works as a command. See the commands with ",
  cliAfter: " in a terminal.",
  devAccount: "Development account",
  devAccountHint:
    "The coordinator runs in development mode, so you typed the account yourself. Type again to see the screen as " +
    "another account.",
  switchAccount: "Enter as another account",
};
const MESSAGES = { ko, en };

interface SettingsDialogProps {
  me: Me;
  section: SettingsSection;
  onSection: (section: SettingsSection) => void;
  onClose: () => void;
  theme: ThemeMode;
  onTheme: (theme: ThemeMode) => void;
}

/** 설정 창입니다. 테마, 언어, 알림은 이 브라우저에 저장하고 자격 증명은 조정자에 등록합니다. */
export function SettingsDialog({ me, section, onSection, onClose, theme, onTheme }: SettingsDialogProps) {
  const t = useMessages(MESSAGES);
  const general = <General theme={theme} onTheme={onTheme} />;
  return (
    <Frame
      section={section}
      onSection={onSection}
      onClose={onClose}
      sections={[
        { key: "general", label: t.general, icon: <SlidersHorizontal />, content: general },
        { key: "credential", label: t.credential, icon: <KeyRound />, content: <CredentialSettings /> },
        { key: "about", label: t.about, icon: <Info />, content: <About me={me} onClose={onClose} /> },
      ]}
    />
  );
}

function General({ theme, onTheme }: Pick<SettingsDialogProps, "theme" | "onTheme">) {
  const t = useMessages(MESSAGES);
  const { finishNotices } = prefs.use();
  return (
    <>
      <ThemeSetting mode={theme} onMode={onTheme} />
      <LanguageSetting />
      <Setting label={t.finishNotices} hint={t.finishNoticesHint}>
        <Switch
          label={t.finishNotices}
          checked={finishNotices}
          onChange={(on) => prefs.set({ finishNotices: on })}
        />
      </Setting>
    </>
  );
}

function About({ me, onClose }: Pick<SettingsDialogProps, "me" | "onClose">) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const client = useQueryClient();
  const switchAccount = () => {
    onClose();
    setDevUser("");
    void client.resetQueries();
  };
  return (
    <>
      <Facts
        rows={[
          [t.account, me.account],
          [t.role, me.admin ? common.admin : common.user],
          [t.version, me.version],
          [t.address, new URL(".", document.baseURI).href],
          [t.mail, me.notify ? t.mailOn : t.mailOff],
        ]}
      />
      {devUser() && (
        <Setting label={t.devAccount} hint={t.devAccountHint}>
          <Button variant="outline" onClick={switchAccount}>
            {t.switchAccount}
          </Button>
        </Setting>
      )}
      <p className="border-t border-border pt-4 text-meta text-muted-foreground">
        {t.cliBefore}
        <code className="rounded bg-secondary px-1 py-0.5 font-mono">ujucluster --help</code>
        {t.cliAfter}
      </p>
    </>
  );
}
