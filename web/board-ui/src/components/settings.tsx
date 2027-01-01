import type { ReactNode } from "react";
import { Monitor, Moon, Sun } from "lucide-react";
import { cn } from "../lib/cn";
import { type Lang, LANG_LABELS, setLang, useLang, useMessages } from "../lib/i18n";
import type { ThemeMode } from "../lib/theme";

const ko = {
  theme: "테마",
  themeHint: "시스템 설정을 고르면 운영체제의 밝게·어둡게 설정을 따릅니다.",
  themes: { system: "시스템 설정", light: "라이트", dark: "다크" },
  language: "언어",
  languageHint: "화면의 글자를 이 언어로 적습니다. 서버가 보내는 오류 문장은 영어입니다.",
};
const en: typeof ko = {
  theme: "Theme",
  themeHint: "System follows the light or dark setting of the operating system.",
  themes: { system: "System", light: "Light", dark: "Dark" },
  language: "Language",
  languageHint: "Shows the screen in this language. Error messages from the server stay in English.",
};
const MESSAGES = { ko, en };

interface SettingProps {
  label: string;
  hint?: ReactNode;
  /** 참이면 고르는 부품(`children`)을 오른쪽이 아니라 아래에 둡니다. */
  stacked?: boolean;
  children: ReactNode;
}

/** 설정 한 줄입니다. */
export function Setting({ label, hint, stacked, children }: SettingProps) {
  return (
    <div
      className={cn(
        "flex gap-x-6 gap-y-3 border-b border-border py-4 last:border-b-0",
        stacked ? "flex-col" : "items-center justify-between",
      )}
    >
      <div className={cn("min-w-0", stacked ? "max-w-prose" : "flex-1")}>
        <div className="text-shell font-medium">{label}</div>
        {hint && <div className="mt-1 text-[13px] leading-5 text-muted-foreground">{hint}</div>}
      </div>
      {children}
    </div>
  );
}

const THEMES = [
  { mode: "system", icon: Monitor },
  { mode: "light", icon: Sun },
  { mode: "dark", icon: Moon },
] as const;

export function ThemeSetting({ mode: chosen, onMode }: { mode: ThemeMode; onMode: (mode: ThemeMode) => void }) {
  const t = useMessages(MESSAGES);
  return (
    <Setting label={t.theme} hint={t.themeHint} stacked>
      <div className="grid grid-cols-3 gap-2.5" role="radiogroup" aria-label={t.theme}>
        {THEMES.map(({ mode, icon: Icon }) => (
          <button
            key={mode}
            type="button"
            role="radio"
            aria-checked={mode === chosen}
            className={cn(
              "flex flex-col gap-2 rounded-xl border p-2 text-left transition-colors",
              mode === chosen
                ? "border-primary ring-1 ring-primary"
                : "border-border hover:border-input hover:bg-accent/40",
            )}
            onClick={() => onMode(mode)}
          >
            <span className="flex h-16 overflow-hidden rounded-lg border border-border" aria-hidden="true">
              {mode !== "dark" && <ThemePreview theme="light" />}
              {mode !== "light" && <ThemePreview theme="dark" />}
            </span>
            <span className="flex items-center gap-1.5 whitespace-nowrap px-1 pb-0.5 text-shell">
              <Icon className="h-4 w-4 text-muted-foreground max-sm:hidden" />
              {t.themes[mode]}
            </span>
          </button>
        ))}
      </div>
    </Setting>
  );
}

/**
 * 사이드바와 본문, 버튼을 그 테마의 색으로 그린 작은 그림입니다. 색은 tokens.css 의 `light` 와 `dark` 클래스가
 * 정합니다.
 */
function ThemePreview({ theme }: { theme: "light" | "dark" }) {
  return (
    <span className={cn("flex flex-1 bg-background", theme)}>
      <span className="w-1/4 bg-sidebar" />
      <span className="flex flex-1 flex-col gap-1 p-1.5">
        <span className="h-1.5 w-3/5 rounded-full bg-foreground/25" />
        <span className="h-1.5 w-4/5 rounded-full bg-foreground/10" />
        <span className="mt-auto h-2 w-1/3 self-end rounded-full bg-primary" />
      </span>
    </span>
  );
}

export function LanguageSetting() {
  const t = useMessages(MESSAGES);
  const chosen = useLang();
  return (
    <Setting label={t.language} hint={t.languageHint}>
      <div className="flex shrink-0 rounded-lg bg-secondary p-0.5" role="radiogroup" aria-label={t.language}>
        {(Object.keys(LANG_LABELS) as Lang[]).map((lang) => (
          <button
            key={lang}
            type="button"
            role="radio"
            aria-checked={lang === chosen}
            lang={lang}
            className={cn(
              "h-8 rounded-md px-3 text-shell transition-colors",
              lang === chosen
                ? "bg-background font-medium text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground",
            )}
            onClick={() => setLang(lang)}
          >
            {LANG_LABELS[lang]}
          </button>
        ))}
      </div>
    </Setting>
  );
}

interface SwitchProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}

/** 켜고 끄는 스위치입니다. */
export function Switch({ label, checked, onChange }: SwitchProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      className={cn(
        "relative h-6 w-10 shrink-0 rounded-full transition-colors",
        checked ? "bg-primary" : "bg-muted-foreground/75",
      )}
      onClick={() => onChange(!checked)}
    >
      <span
        className={cn(
          "absolute left-0.5 top-0.5 h-5 w-5 rounded-full bg-white shadow",
          "transition-transform motion-reduce:transition-none",
          checked && "translate-x-4",
        )}
      />
    </button>
  );
}

/** 이름과 값을 두 열로 적는 목록입니다. */
export function Facts({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-3 py-4 text-shell">
      {rows.map(([label, value]) => (
        <div key={label} className="contents">
          <dt className="text-muted-foreground">{label}</dt>
          <dd className="min-w-0 break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}
