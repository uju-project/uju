import { useLayoutEffect, useRef } from "react";
import type { ReactNode } from "react";
import clsx from "clsx";

/**
 * 화면 위에 띄우는 창입니다. Esc 나 바깥 클릭으로 닫습니다. 부모가 열 때만 그립니다.
 *
 * 창 안의 내용은 `form` 으로 감싸므로, 주요 버튼을 `type="submit"` 으로 두면 Enter 로도 `onSubmit` 을 부릅니다.
 * `footer` 는 오른쪽 아래에 두는 버튼 줄이고, 주요 동작을 오른쪽 끝에 둡니다. 창을 열 때 포커스를 받을 버튼에는
 * `data-autofocus` 를 붙입니다.
 */
export function Dialog({
  title,
  onClose,
  onSubmit,
  footer,
  wide = false,
  children,
}: {
  title: string;
  onClose: () => void;
  onSubmit?: () => void;
  footer?: ReactNode;
  wide?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  // 부모가 창을 지울 때도 close() 를 거치게 합니다. 브라우저가 창을 열기 전에 포커스가 있던 곳으로 포커스를 돌려줍니다.
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (!dialog.open) dialog.showModal();
    // showModal 은 창 안의 첫 컨트롤에 포커스를 둡니다. 먼저 포커스를 받을 버튼에는 `data-autofocus` 를 붙입니다.
    dialog.querySelector<HTMLElement>("[data-autofocus]")?.focus();
    return () => dialog.close();
  }, []);
  const pressedBackdrop = useRef(false);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onClose={() => {
        // 개발 모드(StrictMode)는 위의 effect 를 한 번 더 실행합니다. 그때 정리 함수가 부른 close() 의 이벤트가 창을 다시 연
        // 뒤에 도착합니다. 창이 열려 있으면 닫힌 것이 아니므로 부모에게 알리지 않습니다.
        if (ref.current && !ref.current.open) onClose();
      }}
      onMouseDown={(event) => {
        pressedBackdrop.current = event.target === ref.current;
      }}
      onKeyDown={(event) => {
        // 창을 연 Enter 를 계속 누르고 있으면 반복된 키가 주요 버튼을 누릅니다.
        if (event.repeat && event.key === "Enter") event.preventDefault();
      }}
      onClick={(event) => {
        // 창 안에서 누르기 시작해 밖에서 놓은 것(글자를 끌어 고르다 벗어난 경우)은 닫지 않습니다.
        if (event.target === ref.current && pressedBackdrop.current) ref.current?.close();
      }}
      className={clsx(
        "m-auto max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] overflow-y-auto p-0",
        "rounded-xl bg-surface text-ink shadow-float backdrop:bg-black/45",
        wide ? "max-w-xl" : "max-w-md",
      )}
    >
      <form
        className="flex flex-col gap-4 p-5"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit?.();
        }}
      >
        <h2 className="text-lg font-semibold tracking-tight">{title}</h2>
        {children}
        {footer && <div className="flex flex-wrap justify-end gap-2 pt-1">{footer}</div>}
      </form>
    </dialog>
  );
}
