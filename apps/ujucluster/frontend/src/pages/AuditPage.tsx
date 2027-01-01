import { useState } from "react";
import { Badge, Card, useMessages } from "@uju/board-ui";
import { Loadable, Page } from "@/components/Page";
import { Cell, Row, Table } from "@/components/Table";
import { Checkbox } from "@/components/ui/checkbox";
import { useAudit } from "@/hooks/queries";
import { when } from "@/lib/format";
import { COMMON } from "@/lib/messages";

const ko = {
  title: "감사 기록",
  alertsOnly: "경고만",
  headers: ["시각", "사건", "행위자", "노드", "소유자", "작업", "내용", ""],
};
const en: typeof ko = {
  title: "Audit log",
  alertsOnly: "Alerts only",
  headers: ["Time", "Event", "Actor", "Node", "Owner", "Job", "Detail", ""],
};
const MESSAGES = { ko, en };

/** 읽는 기록의 수입니다. 최근 것부터 셉니다. */
const LIMIT = 300;

export function AuditPage() {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const audit = useAudit(LIMIT);
  const [alertsOnly, setAlertsOnly] = useState(false);
  return (
    <Page title={t.title} actions={<Checkbox label={t.alertsOnly} checked={alertsOnly} onChange={setAlertsOnly} />}>
      <Loadable query={audit}>
        {(rows) => (
          <Card>
            <Table headers={t.headers}>
              {rows
                .filter((row) => row.alert || !alertsOnly)
                .map((row) => (
                  <Row key={row.id}>
                    <Cell>{when(row.ts)}</Cell>
                    <Cell>{row.event}</Cell>
                    <Cell>{row.actor || "-"}</Cell>
                    <Cell>{row.node || "-"}</Cell>
                    <Cell>{row.owner || "-"}</Cell>
                    <Cell>{row.job_id ?? "-"}</Cell>
                    <Cell wrap>{row.detail}</Cell>
                    <Cell>{row.alert && <Badge tone="danger">{common.warning}</Badge>}</Cell>
                  </Row>
                ))}
            </Table>
          </Card>
        )}
      </Loadable>
    </Page>
  );
}
