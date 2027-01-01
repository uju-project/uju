import { type FormEvent, useState } from "react";
import { cn } from "@uju/board-ui/cn";
import { useMessages } from "@uju/board-ui/i18n";
import { Setting } from "@uju/board-ui/settings";
import { api } from "@/api/client";
import type { AuditRow, CredentialInfo } from "@/api/types";
import { Loadable } from "@/components/Page";
import { Cell, Row, Table } from "@/components/Table";
import type { ShowToast } from "@/components/Toast";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { useAction, useCredentials } from "@/hooks/queries";
import { when } from "@/lib/format";
import { COMMON } from "@/lib/messages";

const ko = {
  password: "Windows 도메인 비밀번호",
  passwordHint: (owner: string) =>
    `${owner} 의 도메인 비밀번호를 등록합니다. 새로 만드는 비밀번호가 아닙니다. 노드가 작업을 이 계정으로 실행할 때 ` +
    "로그온에 씁니다. 노드마다 그 노드의 키로 암호화해 저장하고 조정자는 복호화하지 못합니다. 도메인 비밀번호를 " +
    "바꾸면 다시 등록하세요.",
  notRegistered: "등록 안 됨",
  needed: "등록해야 작업이 배정됩니다.",
  valid: "유효",
  invalid: "무효",
  passwordField: "도메인 비밀번호",
  register: "등록",
  registerAgain: "다시 등록",
  registering: "자격 증명 등록",
  registered: "등록한 자격 증명",
  registeredHint: (registered: string, used: string, nodes: string) =>
    `등록 ${registered} · 마지막 사용 ${used} · 노드 ${nodes}`,
  remove: "삭제",
  removing: "자격 증명 삭제",
  decrypts: "최근 복호화 기록",
  decryptsHint: "노드가 이 자격 증명을 풀어 쓴 기록입니다. 배정하지 않은 복호화는 경고로 표시합니다.",
  headers: ["시각", "사건", "노드", "작업", "", "내용"],
};
const en: typeof ko = {
  password: "Windows domain password",
  passwordHint: (owner) =>
    `Registers the domain password of ${owner}. It is not a new password. Nodes use it to log on when they run jobs ` +
    "as this account. Each node stores it encrypted with its own key, and the coordinator cannot decrypt it. " +
    "Register again after you change your domain password.",
  notRegistered: "Not registered",
  needed: "Jobs are assigned only after you register.",
  valid: "Valid",
  invalid: "Invalid",
  passwordField: "Domain password",
  register: "Register",
  registerAgain: "Register again",
  registering: "Register credential",
  registered: "Registered credential",
  registeredHint: (registered, used, nodes) => `Registered ${registered} · Last used ${used} · Nodes ${nodes}`,
  remove: "Delete",
  removing: "Delete credential",
  decrypts: "Recent decryptions",
  decryptsHint:
    "Records of nodes decrypting this credential. A decryption without an assignment is marked as an alert.",
  headers: ["Time", "Event", "Node", "Job", "", "Detail"],
};
const MESSAGES = { ko, en };

/** 노드가 작업을 실행할 때 쓰는 Windows 자격 증명입니다. */
export function CredentialSettings() {
  const credential = useCredentials();
  return <Loadable query={credential}>{(info) => <Credential info={info} />}</Loadable>;
}

function Credential({ info }: { info: CredentialInfo }) {
  const t = useMessages(MESSAGES);
  const [password, setPassword] = useState("");
  // 화면 위쪽의 알림은 설정 창에 가려지므로 결과를 창 안에 적습니다.
  const [result, setResult] = useState<{ text: string; error: boolean } | null>(null);
  const report: ShowToast = (text, { error = false } = {}) => setResult({ text, error });
  const register = useAction(t.registering, api.setCredential, report);
  const remove = useAction(t.removing, api.deleteCredential, report);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    setResult(null);
    register.mutate(password);
    setPassword("");
  };
  return (
    <>
      <Setting label={t.password} hint={t.passwordHint(info.owner)} stacked>
        <Validity info={info} />
        <form className="flex flex-wrap items-center gap-2" onSubmit={submit}>
          <Input
            type="password"
            aria-label={t.passwordField}
            placeholder={t.passwordField}
            autoComplete="current-password"
            required
            className="w-64 max-w-full"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
          <Button type="submit" disabled={register.isPending}>
            {info.registered ? t.registerAgain : t.register}
          </Button>
        </form>
        {result && (
          <p
            role={result.error ? "alert" : "status"}
            className={cn("text-ui", result.error ? "text-destructive" : "text-success")}
          >
            {result.text}
          </p>
        )}
      </Setting>
      {info.registered && (
        <Setting
          label={t.registered}
          hint={t.registeredHint(when(info.registered_at), when(info.last_used), info.nodes.join(", ") || "-")}
        >
          <Button
            variant="outline"
            className="text-destructive"
            disabled={remove.isPending}
            onClick={() => {
              setResult(null);
              remove.mutate(undefined);
            }}
          >
            {t.remove}
          </Button>
        </Setting>
      )}
      {info.decrypts.length > 0 && <Decrypts rows={info.decrypts} />}
    </>
  );
}

function Validity({ info }: { info: CredentialInfo }) {
  const t = useMessages(MESSAGES);
  const { registered, valid, reason } = info;
  return (
    <div className="flex flex-wrap items-center gap-2 text-ui text-muted-foreground">
      {!registered && <Badge tone="warning">{t.notRegistered}</Badge>}
      {registered && <Badge tone={valid ? "success" : "danger"}>{valid ? t.valid : t.invalid}</Badge>}
      {registered ? reason : t.needed}
    </div>
  );
}

function Decrypts({ rows }: { rows: AuditRow[] }) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  return (
    <Setting label={t.decrypts} hint={t.decryptsHint} stacked>
      <Table headers={t.headers}>
        {rows.map((row) => (
          <Row key={row.id}>
            <Cell>{when(row.ts)}</Cell>
            <Cell>{row.event}</Cell>
            <Cell>{row.node}</Cell>
            <Cell>{row.job_id ?? "-"}</Cell>
            <Cell>{row.alert && <Badge tone="danger">{common.warning}</Badge>}</Cell>
            <Cell wrap>{row.detail}</Cell>
          </Row>
        ))}
      </Table>
    </Setting>
  );
}
