import clsx from "clsx";
import { Settings, UserRound } from "lucide-react";
import { useMessages } from "../lib/i18n";

const ko = {
  open: (name: string) => `설정 열기, 계정 ${name}`,
  openNoAccount: "설정 열기",
  noAccount: "계정",
  settings: "설정",
};
const en: typeof ko = {
  open: (name) => `Open settings, account ${name}`,
  openNoAccount: "Open settings",
  noAccount: "Account",
  settings: "Settings",
};
const MESSAGES = { ko, en };

/** `corp\alice` 을 도메인과 이름으로 나눕니다. 도메인이 없으면 이름만 있습니다. */
export function splitAccount(account: string): { domain: string; name: string } {
  const at = account.indexOf("\\");
  return at < 0
    ? { domain: "", name: account }
    : { domain: account.slice(0, at).toUpperCase(), name: account.slice(at + 1) };
}

/**
 * 화면 왼쪽 아래의 계정 버튼입니다. 누르면 설정 창을 엽니다(`onOpen`). 메뉴를 거치지 않습니다. 오른쪽의 톱니바퀴는 이
 * 버튼이 설정을 연다는 표시입니다.
 *
 * `collapsed` 면 이름의 첫 글자를 적은 동그라미만 그립니다(접은 사이드바). 계정을 모르면(`account` 가 null) 사람
 * 아이콘을 그립니다. `detail` 은 이름 아래에 적는 한 줄이고(도메인, 권한), `alert` 는 동그라미에 찍는 주의 점입니다.
 */
export function AccountButton({
  account,
  detail,
  collapsed,
  alert,
  onOpen,
}: {
  account: string | null;
  detail?: string;
  collapsed: boolean;
  alert?: boolean;
  onOpen: () => void;
}) {
  const t = useMessages(MESSAGES);
  const name = account === null ? "" : splitAccount(account).name;
  return (
    <button
      type="button"
      aria-haspopup="dialog"
      aria-label={account === null ? t.openNoAccount : t.open(account)}
      title={collapsed ? `${account ?? t.noAccount} · ${t.settings}` : t.settings}
      onClick={onOpen}
      className={clsx(
        "flex items-center gap-2.5 rounded-lg text-left transition-colors hover:bg-tray",
        collapsed ? "p-1" : "w-full p-1.5",
      )}
    >
      <span
        className={clsx(
          "relative grid size-8 shrink-0 place-items-center rounded-full",
          "bg-primary/10 text-sm font-semibold uppercase text-primary",
        )}
      >
        {name ? name.slice(0, 1) : <UserRound className="size-4" />}
        {alert && (
          <span className="absolute -right-0.5 -top-0.5 size-2.5 rounded-full border-2 border-page bg-warning" />
        )}
      </span>
      {!collapsed && (
        <>
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium leading-5 text-ink">{name || t.noAccount}</span>
            {detail && <span className="block truncate text-xs text-ink-muted">{detail}</span>}
          </span>
          <Settings className="size-4 shrink-0 text-ink-muted" />
        </>
      )}
    </button>
  );
}
