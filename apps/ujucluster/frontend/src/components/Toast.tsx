import { createContext, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { COMMON } from "@/lib/messages";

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

/** 화면 위쪽에 짧은 알림을 보이는 함수입니다. */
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
      <div
        className={cn(
          "pointer-events-none fixed left-1/2 top-3 z-50 flex w-max max-w-[min(92vw,44rem)] -translate-x-1/2",
          "flex-col items-center gap-1",
        )}
      >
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
      className={cn(
        "pointer-events-auto flex max-w-full items-start gap-2 rounded-xl border py-2 pl-4 pr-2 text-ui shadow-float",
        error ? "border-destructive/60 bg-destructive text-destructive-foreground" : "border-border bg-popover",
      )}
    >
      <span className="min-w-0 whitespace-pre-wrap break-words py-0.5">{message}</span>
      {action && (
        <button
          type="button"
          className="shrink-0 rounded-md border border-current px-2 py-0.5 font-medium hover:bg-black/10"
          onClick={() => {
            action.onClick();
            onDismiss();
          }}
        >
          {action.label}
        </button>
      )}
      <button
        type="button"
        aria-label={t.close}
        className="shrink-0 rounded p-1 opacity-70 hover:bg-black/10 hover:opacity-100"
        onClick={onDismiss}
      >
        <X className="h-3.5 w-3.5" />
      </button>
    </div>
  );
}
