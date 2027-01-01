// 컨트롤이 함께 쓰는 모양입니다. 컨트롤 한 줄의 높이는 32px 이고 글자는 13px 입니다.
import clsx from "clsx";

/** 흰 면의 컨트롤(버튼, 목록 버튼, 날짜 버튼)입니다. 테두리 대신 옅은 그림자로 윤곽을 잡습니다. */
export const CONTROL = clsx(
  "inline-flex h-8 items-center gap-2 whitespace-nowrap rounded-md bg-surface px-3 text-sm text-ink shadow-control",
  "transition-colors hover:bg-pressed disabled:pointer-events-none disabled:opacity-50",
);

/** 컨트롤 아래로 여는 목록과 작은 창입니다. */
export const MENU = "z-40 rounded-lg bg-surface p-1 shadow-float outline-none";

/** 목록의 한 줄입니다. */
export const MENU_ITEM = clsx(
  "flex w-full items-center justify-between gap-4 whitespace-nowrap rounded-md px-2.5 py-1.5",
  "text-left text-sm tabular-nums outline-none hover:bg-tray focus-visible:bg-tray",
);

/** 컨트롤 앞에 적는 이름입니다. */
export const CONTROL_LABEL = "whitespace-nowrap text-sm text-ink-muted";

/** 글자 없이 아이콘만 있는 버튼입니다. 면이 없고, 켜진 토글(`aria-pressed`)은 채움으로 보입니다. */
export const ICON_BUTTON = clsx(
  "grid size-8 shrink-0 place-items-center rounded-md text-ink-muted transition-colors [&>svg]:size-4",
  "hover:bg-tray hover:text-ink aria-pressed:bg-tray aria-pressed:text-ink",
  "disabled:pointer-events-none disabled:opacity-40",
);

/** 글자를 적는 칸입니다(한 줄 입력, 여러 줄 입력). 여러 줄 입력은 `h-auto py-2` 를 더합니다. */
export const INPUT = clsx(
  "h-8 min-w-0 rounded-md bg-surface px-2.5 text-sm text-ink shadow-control",
  "placeholder:text-ink-muted disabled:opacity-50",
);

/** 체크 상자입니다. 브라우저의 상자를 강조색으로 그립니다. */
export const CHECKBOX = "size-4 shrink-0 accent-primary";
