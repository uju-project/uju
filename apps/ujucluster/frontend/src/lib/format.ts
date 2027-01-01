import { pick } from "@uju/board-ui/i18n";

const ko = {
  seconds: (s: number) => `${s}초`,
  minutes: (m: number, s: number) => `${m}분 ${s}초`,
  hours: (h: number, m: number) => `${h}시간 ${m}분`,
  days: (d: number, h: number) => `${d}일 ${h}시간`,
};
const en: typeof ko = {
  seconds: (s) => `${s}s`,
  minutes: (m, s) => `${m}m ${s}s`,
  hours: (h, m) => `${h}h ${m}m`,
  days: (d, h) => `${d}d ${h}h`,
};
const MESSAGES = { ko, en };

const pad = (value: number) => String(value).padStart(2, "0");

/** 유닉스 초를 `MM-DD HH:MM` 으로 적습니다. 없으면 `-` 입니다. */
export function when(seconds: number | null): string {
  return seconds ? whenFull(seconds).slice(5, 16) : "-";
}

/** 유닉스 초를 `YYYY-MM-DD HH:MM:SS` 로 적습니다. 없으면 빈 문자열입니다. */
export function whenFull(seconds: number | null): string {
  if (!seconds) return "";
  const at = new Date(seconds * 1000);
  const date = [at.getFullYear(), pad(at.getMonth() + 1), pad(at.getDate())].join("-");
  return `${date} ${[at.getHours(), at.getMinutes(), at.getSeconds()].map(pad).join(":")}`;
}

/** 작업이나 태스크가 시작하고 끝난 시각입니다(유닉스 초). */
interface Span {
  started_at: number | null;
  ended_at: number | null;
}

/** 시작부터 끝까지 걸린 초입니다. 끝나지 않았으면 지금까지이고, 시작하지 않았으면 `null` 입니다. */
export function elapsedSeconds({ started_at, ended_at }: Span): number | null {
  return started_at ? Math.max(0, (ended_at ?? Date.now() / 1000) - started_at) : null;
}

/** 걸린 시간을 `45초`, `12분 34초`, `2시간 5분` 처럼 적습니다. 시작하지 않았으면 빈 문자열입니다. */
export function elapsed(span: Span): string {
  const seconds = elapsedSeconds(span);
  if (seconds === null) return "";
  const t = pick(MESSAGES);
  const total = Math.round(seconds);
  const [minutes, hours, days] = [60, 3600, 86400].map((unit) => Math.floor(total / unit));
  if (days > 0) return t.days(days, hours % 24);
  if (hours > 0) return t.hours(hours, minutes % 60);
  if (minutes > 0) return t.minutes(minutes, total % 60);
  return t.seconds(total);
}

/** 바이트를 GiB 정수로 적습니다. */
export function gib(bytes: number | null): string {
  return bytes ? (bytes / 1024 ** 3).toFixed(0) : "-";
}

/** 구간의 계약 번호 범위(`0:1000`)입니다. */
export function sliceText(slice: [number, number] | null): string {
  return slice ? slice.join(":") : "";
}
