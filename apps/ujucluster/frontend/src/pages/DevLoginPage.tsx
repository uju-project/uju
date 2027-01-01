import { type FormEvent, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Input, useMessages } from "@uju/board-ui";
import { devUser, setDevUser } from "@/api/client";
import { BrandMark } from "@/components/BrandMark";
import { Muted } from "@/components/Page";
import { Field } from "@/components/ui/field";

const ko = {
  title: "개발용 계정으로 들어가기",
  body:
    "nginx 를 거치지 않고 조정자에 접속했습니다. 이 브라우저가 쓸 계정을 적으세요. 비밀번호는 확인하지 않습니다. " +
    "관리자 화면을 보려면 [coordinator] admins 에 있는 계정을 적습니다.",
  account: "계정",
  enter: "들어가기",
};
const en: typeof ko = {
  title: "Enter with a development account",
  body:
    "This browser reached the coordinator without nginx. Type the account this browser should use. The password is " +
    "not checked. To see the admin screens, use an account listed in [coordinator] admins.",
  account: "Account",
  enter: "Enter",
};
const MESSAGES = { ko, en };

/** 개발 모드의 조정자에 nginx 없이 접속했을 때 계정을 받는 화면입니다. */
export function DevLoginPage() {
  const t = useMessages(MESSAGES);
  const client = useQueryClient();
  const [account, setAccount] = useState(devUser);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setDevUser(account.trim());
    void client.resetQueries();
  };
  return (
    <div className="flex min-h-full items-center justify-center px-4 py-10">
      <form className="flex w-full max-w-sm flex-col gap-4 rounded-xl bg-surface p-6 shadow-card" onSubmit={submit}>
        <BrandMark className="size-10" />
        <h1 className="text-xl font-semibold tracking-tight">{t.title}</h1>
        <Muted>{t.body}</Muted>
        <Field label={t.account}>
          {(id) => (
            <Input
              id={id}
              className="font-mono"
              placeholder="DEV\alice"
              value={account}
              onChange={(event) => setAccount(event.target.value)}
              autoFocus
            />
          )}
        </Field>
        <Button variant="primary" type="submit" disabled={!account.trim()}>
          {t.enter}
        </Button>
      </form>
    </div>
  );
}
