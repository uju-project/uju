import { type ReactNode, useEffect, useRef } from "react";
import { X } from "lucide-react";
import { useMessages } from "@uju/board-ui/i18n";
import { IconButton } from "@/components/ui/button";
import { COMMON } from "@/lib/messages";

interface DialogProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
  /** 동작 버튼입니다. 창을 열 때 포커스를 받을 버튼에 `data-autofocus` 를 붙입니다. */
  footer: ReactNode;
}

/** 확인 창입니다. 그리면 열리고, Esc 나 닫기 버튼, 창의 바깥을 누르면 닫힙니다. */
export function Dialog({ title, onClose, children, footer }: DialogProps) {
  const t = useMessages(COMMON);
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current || dialog.current.open) return;
    dialog.current.showModal();
    // showModal 은 첫 버튼인 닫기 버튼에 포커스를 둡니다.
    dialog.current.querySelector<HTMLElement>("[data-autofocus]")?.focus();
  }, []);
  // `close()` 로 닫으면 창을 열기 전에 있던 요소로 브라우저가 포커스를 되돌립니다.
  const close = () => dialog.current?.close();
  const pressedOutside = useRef(false);
  return (
    <dialog
      ref={dialog}
      onClose={onClose}
      // 바깥을 누르면 target 이 dialog 자신입니다. 안에서 누르기 시작해 밖에서 놓은 클릭으로는 닫지 않습니다.
      onMouseDown={(event) => {
        pressedOutside.current = event.target === dialog.current;
      }}
      onClick={(event) => {
        if (event.target === dialog.current && pressedOutside.current) close();
      }}
      onKeyDown={(event) => {
        // 창을 연 Enter 를 계속 누르고 있으면 반복된 키가 확인 버튼을 누릅니다.
        if (event.repeat && event.key === "Enter") event.preventDefault();
      }}
      className="w-[min(32rem,calc(100vw-2rem))] rounded-2xl bg-popover p-0 shadow-float backdrop:bg-black/45"
    >
      <div className="flex items-center justify-between gap-3 pl-5 pr-3 pt-3">
        <h2 className="min-w-0 truncate text-base font-semibold tracking-tight">{title}</h2>
        <IconButton label={t.close} onClick={close}>
          <X />
        </IconButton>
      </div>
      <div className="flex max-h-[60vh] flex-col gap-3 overflow-y-auto px-5 py-3 text-ui">{children}</div>
      <div className="flex flex-wrap justify-end gap-2 px-5 pb-4 pt-2">{footer}</div>
    </dialog>
  );
}
