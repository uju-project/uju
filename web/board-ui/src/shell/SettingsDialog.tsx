import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import clsx from "clsx";
import { Monitor, Moon, Sun, X } from "lucide-react";
import { Segmented } from "../controls/Segmented";
import { LANGS, LANG_LABELS, setLang, useLang, useMessages } from "../lib/i18n";
import type { Lang } from "../lib/i18n";
import { setThemeMode, useThemeMode } from "../lib/theme";
import type { ThemeMode } from "../lib/theme";
import { navItemClass } from "./AppSidebar";

/** 설정 창입니다. 폰 폭에서는 화면을 가득 채웁니다. */
const WINDOW = clsx(
  "m-auto h-[min(36rem,calc(100dvh-2rem))] w-[min(52rem,calc(100vw-2rem))] max-w-none overflow-hidden p-0",
  "rounded-2xl bg-surface text-ink shadow-float backdrop:bg-black/45",
  "max-sm:h-[100dvh] max-sm:max-h-none max-sm:w-screen max-sm:rounded-none",
);

const ko = {
  settings: "설정",
  sections: "설정 갈래",
  closeSettings: "설정 닫기",
  close: "닫기 (Esc)",
  theme: "테마",
  themeHint: "시스템 설정을 고르면 운영체제의 밝게·어둡게 설정을 따릅니다.",
  themes: { system: "시스템 설정", light: "라이트", dark: "다크" } as Record<ThemeMode, string>,
  language: "언어",
  languageOnly: "화면의 글자를 이 언어로 적습니다.",
  languageHint: {
    ko: "화면의 글자를 이 언어로 적습니다. 서버가 보내는 오류 문장은 한국어 그대로입니다.",
    en: "화면의 글자를 이 언어로 적습니다. 서버가 보내는 오류 문장은 영어 그대로입니다.",
  } as Record<Lang, string>,
};
const en: typeof ko = {
  settings: "Settings",
  sections: "Settings sections",
  closeSettings: "Close settings",
  close: "Close (Esc)",
  theme: "Theme",
  themeHint: "System follows the light or dark setting of the operating system.",
  themes: { system: "System", light: "Light", dark: "Dark" },
  language: "Language",
  languageOnly: "Shows the screen in this language.",
  languageHint: {
    ko: "Shows the screen in this language. Error messages from the server stay in Korean.",
    en: "Shows the screen in this language. Error messages from the server stay in English.",
  },
};
const MESSAGES = { ko, en };

/** 설정 창의 갈래 하나입니다. `content` 는 그 갈래를 골랐을 때만 그립니다. */
export interface SettingsSectionItem<K extends string> {
  key: K;
  label: string;
  icon: ReactNode;
  content: ReactNode;
}

/**
 * 설정 창입니다. 지금 보던 화면 위에 띄우고, 왼쪽에서 갈래를 고릅니다. Esc, 바깥 클릭, 닫기 버튼으로 닫습니다.
 *
 * 갈래와 그 내용은 앱이 정합니다. 앱마다 같은 것(테마·언어 고르기, 한 줄의 틀, 스위치, 정보 표)은 이 파일의
 * 부품을 씁니다. 부모가 열 때만 그립니다.
 */
export function SettingsDialog<K extends string>({
  sections,
  section,
  onSection,
  onClose,
}: {
  sections: SettingsSectionItem<K>[];
  section: K;
  onSection: (section: K) => void;
  onClose: () => void;
}) {
  const t = useMessages(MESSAGES);
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  // 닫기는 dialog.close() 로 합니다. 브라우저가 창을 열기 전에 포커스가 있던 곳으로 포커스를 돌려줍니다.
  const close = () => ref.current?.close();
  const pressedBackdrop = useRef(false);
  const current = sections.find((item) => item.key === section) ?? sections[0];
  return (
    <dialog
      ref={ref}
      aria-label={t.settings}
      onClose={onClose}
      onMouseDown={(event) => {
        pressedBackdrop.current = event.target === ref.current;
      }}
      onClick={(event) => {
        // 창 바깥(배경)을 누르면 닫습니다. 배경 클릭의 target 은 dialog 자신입니다. 창 안에서 누르기 시작해 밖에서 놓은
        // 것(입력 칸의 글자를 끌어 고르다 벗어난 경우)은 닫지 않습니다.
        if (event.target === ref.current && pressedBackdrop.current) close();
      }}
      className={WINDOW}
    >
      <div className="flex h-full flex-col sm:flex-row">
        <div className="flex shrink-0 flex-col gap-3 bg-page p-3 max-sm:border-b sm:w-52 sm:border-r sm:p-4">
          <div className="flex items-center justify-between">
            <h2 className="px-2 text-lg font-semibold tracking-tight">{t.settings}</h2>
            <CloseButton className="sm:hidden" label={t.closeSettings} title={t.close} onClick={close} />
          </div>
          <div
            className="flex gap-0.5 overflow-x-auto sm:flex-col"
            role="tablist"
            aria-label={t.sections}
            onKeyDown={(event) => {
              // 탭 목록의 관례대로 화살표 키로 옆 갈래로 옮깁니다.
              const step =
                event.key === "ArrowDown" || event.key === "ArrowRight"
                  ? 1
                  : event.key === "ArrowUp" || event.key === "ArrowLeft"
                    ? -1
                    : 0;
              if (step === 0) return;
              event.preventDefault();
              const at = sections.findIndex((item) => item.key === current.key);
              const next = sections[(at + step + sections.length) % sections.length];
              onSection(next.key);
              event.currentTarget.querySelector<HTMLElement>(`[data-section="${next.key}"]`)?.focus();
            }}
          >
            {sections.map((item) => (
              <button
                key={item.key}
                type="button"
                role="tab"
                data-section={item.key}
                tabIndex={item.key === current.key ? 0 : -1}
                aria-selected={item.key === current.key}
                className={clsx(navItemClass(item.key === current.key), "px-2.5 [&>svg]:size-4")}
                onClick={() => onSection(item.key)}
              >
                {item.icon}
                {item.label}
              </button>
            ))}
          </div>
        </div>
        <div className="flex min-h-0 min-w-0 flex-1 flex-col" role="tabpanel" aria-label={current.label}>
          <div className="flex h-14 shrink-0 items-center justify-between pl-6 pr-3 max-sm:hidden">
            <h3 className="text-lg font-semibold tracking-tight">{current.label}</h3>
            <CloseButton label={t.closeSettings} title={t.close} onClick={close} />
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-4 pb-6 pt-4 sm:px-6 sm:pt-1">{current.content}</div>
        </div>
      </div>
    </dialog>
  );
}

function CloseButton({
  label,
  title,
  onClick,
  className,
}: {
  label: string;
  title: string;
  onClick: () => void;
  className?: string;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      title={title}
      className={clsx(
        "grid size-8 place-items-center rounded-md text-ink-muted transition-colors hover:bg-tray hover:text-ink",
        className,
      )}
      onClick={onClick}
    >
      <X className="size-4" />
    </button>
  );
}

/** 설정 한 줄입니다. 왼쪽에 이름과 설명, 오른쪽이나 아래에 고르는 것을 둡니다. */
export function Setting({
  label,
  hint,
  stacked,
  children,
}: {
  label: string;
  hint?: ReactNode;
  stacked?: boolean;
  children: ReactNode;
}) {
  return (
    <div
      className={clsx(
        "flex gap-x-6 gap-y-3 border-b py-4 last:border-b-0",
        stacked ? "flex-col" : "items-center justify-between",
      )}
    >
      <div className={clsx("min-w-0", stacked ? "max-w-prose" : "flex-1")}>
        <div className="font-medium">{label}</div>
        {hint && <div className="mt-1 text-sm leading-5 text-ink-muted">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

const THEME_ICONS = { system: Monitor, light: Sun, dark: Moon } as const;

/** 테마를 고르는 줄입니다. 세 테마를 작은 그림과 함께 보입니다. */
export function ThemeSetting() {
  const t = useMessages(MESSAGES);
  const mode = useThemeMode();
  return (
    <Setting label={t.theme} hint={t.themeHint} stacked>
      <div className="grid grid-cols-3 gap-2.5" role="radiogroup" aria-label={t.theme}>
        {(Object.keys(THEME_ICONS) as ThemeMode[]).map((item) => {
          const Icon = THEME_ICONS[item];
          const on = item === mode;
          return (
            <button
              key={item}
              type="button"
              role="radio"
              aria-checked={on}
              className={clsx(
                "flex flex-col gap-2 rounded-xl p-2 text-left transition-colors",
                on ? "ring-2 ring-primary" : "ring-1 ring-hairline hover:bg-pressed",
              )}
              onClick={() => setThemeMode(item)}
            >
              <ThemePreview mode={item} />
              <span className="flex items-center gap-1.5 whitespace-nowrap px-1 pb-0.5 text-sm">
                <Icon className="size-4 text-ink-muted max-sm:hidden" />
                {t.themes[item]}
              </span>
            </button>
          );
        })}
      </div>
    </Setting>
  );
}

/**
 * 테마를 고르기 전에 보는 작은 그림입니다. 바탕과 카드, 강조색 단추를 그 테마의 색으로 그립니다.
 *
 * 조각에 `dark`·`light` 클래스를 붙여 색 변수에서 그 테마 값을 그대로 씁니다. 색을 따로 적지 않습니다.
 */
function ThemePreview({ mode }: { mode: ThemeMode }) {
  const pane = (dark: boolean) => (
    <div className={clsx("flex h-full flex-1 gap-1.5 bg-page p-1.5", dark ? "dark" : "light")}>
      <div className="flex w-1/4 flex-col gap-1 pt-0.5">
        <div className="h-1 w-full rounded-full bg-ink/25" />
        <div className="h-1 w-2/3 rounded-full bg-ink/10" />
      </div>
      <div className="flex flex-1 flex-col gap-1 rounded bg-surface p-1.5 shadow-card">
        <div className="h-1.5 w-3/5 rounded-full bg-ink/25" />
        <div className="h-1.5 w-4/5 rounded-full bg-ink/10" />
        <div className="mt-auto h-2 w-1/3 self-end rounded-full bg-primary" />
      </div>
    </div>
  );
  return (
    <div className="flex h-16 overflow-hidden rounded-lg ring-1 ring-hairline" aria-hidden="true">
      {mode !== "dark" && pane(false)}
      {mode !== "light" && pane(true)}
    </div>
  );
}

/**
 * 화면 언어를 고르는 줄입니다. 고르면 바로 바뀝니다. `serverLang` 은 서버가 오류 문장을 적는 언어이고, 서버의 문장을
 * 보이지 않는 화면은 생략합니다.
 */
export function LanguageSetting({ serverLang }: { serverLang?: Lang }) {
  const t = useMessages(MESSAGES);
  const lang = useLang();
  return (
    <Setting label={t.language} hint={serverLang ? t.languageHint[serverLang] : t.languageOnly}>
      <Segmented
        ariaLabel={t.language}
        value={lang}
        onChange={setLang}
        options={LANGS.map((item) => ({ value: item, label: LANG_LABELS[item], lang: item }))}
      />
    </Setting>
  );
}

/** 켜고 끄는 스위치입니다. */
export function Switch({
  label,
  checked,
  onChange,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className={clsx(
        "relative h-6 w-10 shrink-0 rounded-full transition-colors",
        checked ? "bg-primary" : "bg-ink-muted/75",
      )}
      onClick={() => onChange(!checked)}
    >
      <span
        className={clsx(
          "absolute left-0.5 top-0.5 size-5 rounded-full bg-white shadow",
          "transition-transform motion-reduce:transition-none",
          checked && "translate-x-4",
        )}
      />
    </button>
  );
}

/** 이름과 값을 두 열로 적는 표입니다(정보 갈래). */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-3 py-4">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-ink-muted">{label}</dt>
          <dd className="min-w-0 break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
