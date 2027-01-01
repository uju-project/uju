import { createContext, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { CircleAlert, CircleCheck, X } from "lucide-react";
import { cx, IconButton, useMessages } from "@uju/board-ui";
import { COMMON } from "@/lib/messages";

/** 알림이 쌓이는 화면의 오른쪽 아래입니다. 알림이 없는 곳은 아래의 화면을 그대로 누를 수 있습니다. */
const STACK = cx(
  "pointer-events-none fixed bottom-4 right-4 z-50",
  "flex max-w-[min(28rem,calc(100vw-2rem))] flex-col gap-2",
);

interface ToastOptions {
  error?: boolean;
  /** 참이면 사용자가 닫을 때까지 남깁니다. 사용자가 할 일이 있는 알림에 씁니다. */
  sticky?: boolean;
  /** 알림에 두는 버튼입니다. 누르면 알림도 닫습니다. */
  action?: { label: string; onClick: () => void };
}

export type ShowToast = (message: string, options?: ToastOptions) => void;

interface Toast extends ToastOptions {
  id: number;
  message: string;
}

/** 한 번에 보이는 알림의 수입니다. 넘으면 `sticky` 가 아닌 알림을 오래된 것부터 지웁니다. */
const LIMIT = 5;

/** `sticky` 가 아닌 알림이 보이는 시간(ms)입니다. */
const LIFETIME = { info: 4000, error: 8000 };

const ToastContext = createContext<ShowToast>(() => undefined);

/** 화면 오른쪽 아래에 짧은 알림을 보이는 함수입니다. */
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const dismiss = (id: number) => setToasts((old) => old.filter((toast) => toast.id !== id));
  const show = useRef<ShowToast>((message, options) => {
    const toast = { id: nextId.current++, message, ...options };
    setToasts((old) => dropOldest([...old.filter((shown) => shown.message !== message), toast]));
  });
  return (
    <ToastContext.Provider value={show.current}>
      {children}
      <div className={STACK}>
        {toasts.map((toast) => (
          <ToastItem key={toast.id} toast={toast} onDismiss={() => dismiss(toast.id)} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

function dropOldest(toasts: Toast[]): Toast[] {
  let extra = toasts.length - LIMIT;
  return toasts.filter((toast) => toast.sticky || extra-- <= 0);
}

function ToastItem({ toast, onDismiss }: { toast: Toast; onDismiss: () => void }) {
  const t = useMessages(COMMON);
  const { message, error, sticky, action } = toast;
  const Icon = error ? CircleAlert : CircleCheck;
  const dismiss = useRef(onDismiss);
  dismiss.current = onDismiss;
  useEffect(() => {
    if (sticky) return;
    const timer = window.setTimeout(() => dismiss.current(), error ? LIFETIME.error : LIFETIME.info);
    return () => window.clearTimeout(timer);
  }, [error, sticky]);
  return (
    <div
      role={error ? "alert" : "status"}
      className={cx(
        "pointer-events-auto flex items-start gap-2.5 py-2.5 pl-3.5 pr-2",
        "rounded-lg bg-surface text-sm shadow-float",
      )}
    >
      <Icon className={cx("mt-px size-4 shrink-0", error ? "text-danger" : "text-success")} aria-hidden />
      <span className="min-w-0 flex-1 whitespace-pre-wrap [overflow-wrap:anywhere]">{message}</span>
      {action && (
        <button
          type="button"
          className="-my-0.5 shrink-0 rounded-md px-2 py-0.5 font-medium text-primary hover:bg-primary/10"
          onClick={() => {
            action.onClick();
            onDismiss();
          }}
        >
          {action.label}
        </button>
      )}
      <IconButton label={t.close} className="-my-1 size-7" onClick={onDismiss}>
        <X />
      </IconButton>
    </div>
  );
}
