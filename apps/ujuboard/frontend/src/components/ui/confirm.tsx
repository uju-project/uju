// 사용자에게 되묻는 창입니다. 어디서든 `await confirm({…})` 으로 띄우고, 앱은 `<ConfirmHost />` 를 한 번 그립니다.

import { useSyncExternalStore } from "react";
import { Button, Dialog, useMessages } from "@uju/board-ui";
import { APP } from "@/lib/messages";

interface Question {
  /** 하려는 동작의 이름입니다. 창의 제목과 확인 버튼에 적습니다. */
  title: string;
  text: string;
  /** 되돌릴 수 없는 동작입니다. */
  danger?: boolean;
}

interface Pending extends Question {
  answer: (confirmed: boolean) => void;
}

let pending: Pending | null = null;
const listeners = new Set<() => void>();

function show(next: Pending | null) {
  pending = next;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

/** 창을 띄우고, 사용자가 확인했는지를 반환합니다. 먼저 띄운 창이 있으면 그 창은 취소한 것으로 닫습니다. */
export function confirm(question: Question): Promise<boolean> {
  return new Promise((answer) => {
    pending?.answer(false);
    show({ ...question, answer });
  });
}

export function ConfirmHost() {
  const t = useMessages(APP);
  const question = useSyncExternalStore(subscribe, () => pending);
  if (!question) return null;
  const finish = (confirmed: boolean) => {
    question.answer(confirmed);
    if (pending === question) show(null);
  };
  return (
    <Dialog
      // 이어서 묻는 창은 새로 엽니다.
      key={question.text}
      title={question.title}
      onClose={() => finish(false)}
      onSubmit={() => finish(true)}
      footer={
        <>
          <Button onClick={() => finish(false)}>{t.cancel}</Button>
          <Button type="submit" variant={question.danger ? "danger" : "primary"} data-autofocus>
            {question.title}
          </Button>
        </>
      }
    >
      <p className="whitespace-pre-wrap text-ink-secondary [overflow-wrap:anywhere]">{question.text}</p>
    </Dialog>
  );
}
