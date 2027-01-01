import { Settings, UserRound } from "lucide-react";
import { cn } from "../lib/cn";
import { useMessages } from "../lib/i18n";

const ko = {
  open: (name: string) => `설정 열기, 계정 ${name}`,
  openWithoutAccount: "설정 열기",
  noAccount: "계정",
  settings: "설정",
};
const en: typeof ko = {
  open: (name) => `Open settings, account ${name}`,
  openWithoutAccount: "Open settings",
  noAccount: "Account",
  settings: "Settings",
};
const MESSAGES = { ko, en };

/** `corp\alice` 를 도메인 `CORP` 와 이름 `alice` 로 나눕니다. 도메인이 없으면 이름만 있습니다. */
export function splitAccount(account: string): { domain: string; name: string } {
  const at = account.indexOf("\\");
  return { domain: account.slice(0, Math.max(at, 0)).toUpperCase(), name: account.slice(at + 1) };
}

interface AccountButtonProps {
  /** 접속한 계정입니다. 모르면 `null` 이고 사람 아이콘을 그립니다. */
  account: string | null;
  /** 이름 아래에 적는 한 줄입니다(도메인, 권한). */
  detail?: string;
  /** 참이면 이름의 첫 글자만 그립니다. */
  collapsed: boolean;
  /** 참이면 이름 옆에 주의를 알리는 점을 찍습니다. */
  alert?: boolean;
  onOpen: () => void;
}

/** 사이드바 맨 아래의 계정입니다. 누르면 설정 창을 엽니다. */
export function AccountButton({ account, detail, collapsed, alert, onOpen }: AccountButtonProps) {
  const t = useMessages(MESSAGES);
  const name = account && splitAccount(account).name;
  return (
    <button
      type="button"
      aria-haspopup="dialog"
      aria-label={account ? t.open(account) : t.openWithoutAccount}
      title={collapsed ? `${account ?? t.noAccount} · ${t.settings}` : t.settings}
      onClick={onOpen}
      className={cn(
        "flex items-center gap-2.5 rounded-lg text-left transition-colors hover:bg-accent/70",
        collapsed ? "p-1" : "w-full p-1.5",
      )}
    >
      <span
        className={cn(
          "relative flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-primary/10",
          "text-shell font-semibold uppercase text-primary",
        )}
      >
        {name ? name[0] : <UserRound className="h-4 w-4" />}
        {alert && (
          <span className="absolute -right-0.5 -top-0.5 h-2.5 w-2.5 rounded-full border-2 border-sidebar bg-warning" />
        )}
      </span>
      {!collapsed && (
        <>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-shell font-medium leading-5">{name || t.noAccount}</span>
            {detail && <span className="block truncate text-shell-sm text-muted-foreground">{detail}</span>}
          </span>
          <Settings className="h-4 w-4 shrink-0 text-muted-foreground" />
        </>
      )}
    </button>
  );
}
