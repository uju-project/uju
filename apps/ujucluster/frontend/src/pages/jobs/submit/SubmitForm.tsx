import { type ReactNode, useId, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { pick, useMessages } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import type { Job, Me } from "@/api/types";
import { Notice } from "@/components/Page";
import { useToast } from "@/components/Toast";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Field, Input } from "@/components/ui/field";
import { isEnded, isMine } from "@/lib/jobs";
import { COMMON } from "@/lib/messages";
import { defaultOutDir, folderKey } from "@/lib/paths";
import { go, jobPath } from "@/lib/route";
import { PrioritySelect } from "../PrioritySelect";
import { defaults, drafts, type Form, formOf, newForm, saveDefaults, toBody } from "./form";
import { NodePicker } from "./NodePicker";

const ko = {
  submitted: (id: number) => `작업 ${id}번을 제출했습니다.`,
  restored: "앞서 적던 값을 다시 채웠습니다.",
  reset: "처음 값으로 되돌리기",
  what: "무엇을 계산하나",
  workDirHint: "uju.toml 이 있는 공유 폴더(UNC)입니다. 무엇을 계산할지는 그 파일이 정합니다.",
  workDirExample: "예: \\\\server\\work\\202602",
  outDirHint: "결과와 로그를 쓰는 폴더입니다. 비우면 작업 폴더 아래의 out 입니다.",
  outDirDefault: "<작업 폴더>\\out",
  force: "덮어쓰기",
  forceHint: "산출물 폴더에 남은 이전 결과 위에 씁니다.",
  inUse: (id: number) =>
    `작업 ${id}번이 아직 이 산출물 폴더에 쓰고 있습니다. 두 작업이 같은 폴더에 쓰면 결과가 섞입니다. ` +
    `산출물 폴더를 바꾸거나, 작업 ${id}번이 끝난 뒤에 제출하세요.`,
  used: (id: number) =>
    `작업 ${id}번이 이 산출물 폴더에 결과를 남겼습니다. 덮어쓰거나 산출물 폴더를 바꾸지 않으면 새 작업은 ` +
    "첫 단계(구간 나누기)에서 「The output folder is not empty」로 실패합니다.",
  name: "이름",
  nameHint: "목록에 보이는 이름입니다. 비우면 작업 폴더 이름입니다.",
  where: "어느 노드에서",
  nodes: "노드 지정",
  pickedOnly: (count: number) => `고른 ${count}대에만 배정합니다.`,
  anyNode: "고르지 않으면 승인된 아무 노드에나 배정합니다.",
  nodeCount: "동시에 쓸 노드 수",
  nodeCountHint: (count: number) => `0 이면 고른 ${count}대를 모두 씁니다.`,
  tooMany: (count: number) => `고른 노드(${count}대)보다 많습니다.`,
  noNodes: "1 이상을 적거나 노드를 고르세요.",
  pieces: "구간 수",
  piecesHint: "0 이면 노드 수와 같습니다.",
  workers: "노드 안 워커(-j)",
  workersHint: "0 이면 노드가 메모리를 보고 정합니다.",
  how: "어떻게",
  priorityHint: "높은 작업의 구간을 먼저 배정합니다. 제출한 뒤에도 바꿀 수 있습니다.",
  merge: "합치기",
  mergeHint: "구간이 모두 끝나면 결과를 산출물 폴더에 합칩니다.",
  notify: "끝나면 메일",
  notifyHint: "작업이 완료·실패·취소로 끝나면 메일로 알립니다.",
  failed: (reason: string) => `제출하지 못했습니다: ${reason}`,
  submitOver: "덮어쓰고 제출",
  submitKeep: "덮어쓰지 않고 제출",
  submit: "제출",
  runsAs: (account: string) => `${account} 계정으로 실행합니다`,
};
const en: typeof ko = {
  submitted: (id) => `Submitted job ${id}.`,
  restored: "Restored the values you were typing.",
  reset: "Reset to the first values",
  what: "What to calculate",
  workDirHint: "The shared folder (UNC) that holds uju.toml. That file decides what is calculated.",
  workDirExample: "e.g. \\\\server\\work\\202602",
  outDirHint: "The folder for results and logs. Empty means out under the work folder.",
  outDirDefault: "<work folder>\\out",
  force: "Overwrite",
  forceHint: "Writes over earlier results left in the output folder.",
  inUse: (id) =>
    `Job ${id} is still writing to this output folder. Two jobs writing to one folder mix their results. ` +
    `Change the output folder, or submit after job ${id} ends.`,
  used: (id) =>
    `Job ${id} left results in this output folder. Unless you overwrite or change the output folder, the new job ` +
    "fails at its first step (splitting into pieces) because the output folder is not empty.",
  name: "Name",
  nameHint: "The name shown in the list. Empty means the name of the work folder.",
  where: "On which nodes",
  nodes: "Named nodes",
  pickedOnly: (count) => `Assigns only to the ${count} selected nodes.`,
  anyNode: "With none selected, any approved node is used.",
  nodeCount: "Nodes at once",
  nodeCountHint: (count) => `0 uses all ${count} selected nodes.`,
  tooMany: (count) => `More than the selected nodes (${count}).`,
  noNodes: "Type 1 or more, or select nodes.",
  pieces: "Pieces",
  piecesHint: "0 means the same as the number of nodes.",
  workers: "Workers per node (-j)",
  workersHint: "0 lets the node decide from its memory.",
  how: "How",
  priorityHint: "Pieces of higher jobs are assigned first. You can change it after submitting.",
  merge: "Merge",
  mergeHint: "When all pieces finish, merges the results into the output folder.",
  notify: "Mail at the end",
  notifyHint: "Sends a mail when the job finishes, fails or is canceled.",
  failed: (reason) => `Could not submit: ${reason}`,
  submitOver: "Overwrite and submit",
  submitKeep: "Submit without overwriting",
  submit: "Submit",
  runsAs: (account) => `Runs as ${account}`,
};
const MESSAGES = { ko, en };

/** 작업 폴더 입력칸이 추천하는 폴더의 최대 수입니다. */
const SUGGESTIONS = 12;

interface SubmitFormProps {
  me: Me;
  /** 이 작업의 설정을 채웁니다. 없으면 새 작업입니다. */
  source?: Job;
  /** 지금 목록에 있는 작업입니다. 작업 폴더를 추천하고, 산출물 폴더가 겹치는 작업을 찾는 데 씁니다. */
  recent: Job[];
  onClose: () => void;
}

/** 작업 제출 폼입니다. 무엇을 계산할지는 작업 폴더의 `uju.toml` 이 정하고, 폼은 어디에 어떻게 배정할지를 정합니다. */
export function SubmitForm({ me, source, recent, onClose }: SubmitFormProps) {
  const t = useMessages(MESSAGES);
  const common = useMessages(COMMON);
  const saved = defaults.use();
  const [initial] = useState(() => (source ? formOf(source) : newForm(saved)));
  const draftKey = source?.id ?? null;
  const [restored, setRestored] = useState(drafts.has(draftKey));
  const [form, setForm] = useState(drafts.get(draftKey) ?? initial);
  const submit = useSubmit(() => {
    drafts.delete(draftKey);
    saveDefaults(form);
  });

  const change = (changes: Partial<Form>) => {
    const next = { ...form, ...changes };
    setForm(next);
    if (JSON.stringify(next) === JSON.stringify(initial)) drafts.delete(draftKey);
    else drafts.set(draftKey, next);
    submit.reset();
  };

  const nodeCount = Number(form.node_count);
  const picked = form.nodes.length;
  const nodeCountError =
    picked > 0 && nodeCount > picked ? t.tooMany(picked) : picked === 0 && nodeCount < 1 ? t.noNodes : undefined;
  const { writing, used } = jobsAt(form.out_dir.trim() || defaultOutDir(form.work_dir), recent, source);
  const mustChoose = used !== undefined && !form.force;
  const blocked = submit.isPending || nodeCountError !== undefined || writing !== undefined;
  const send = (force: boolean) => {
    if (!blocked) submit.mutate(toBody({ ...form, force, notify: form.notify && me.notify }));
  };

  const workDirs = new Set(recent.filter((job) => isMine(job, me)).map((job) => job.work_dir));
  const workDirList = useId();
  return (
    <form
      className="flex min-h-full flex-col"
      onSubmit={(event) => {
        event.preventDefault();
        send(form.force);
      }}
    >
      <div className="flex max-w-2xl flex-1 flex-col gap-7 px-5 py-5">
        {restored && (
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg bg-secondary px-3 py-2 text-ui">
            {t.restored}
            <button
              type="button"
              className="text-primary underline-offset-2 hover:underline"
              onClick={() => {
                change(initial);
                setRestored(false);
              }}
            >
              {t.reset}
            </button>
          </p>
        )}

        <Group title={t.what}>
          <Field label={common.workDir} hint={t.workDirHint}>
            {(id) => (
              <>
                <Input
                  id={id}
                  required
                  autoFocus={!source}
                  list={workDirList}
                  placeholder={t.workDirExample}
                  className="font-mono placeholder:font-sans"
                  value={form.work_dir}
                  onChange={(event) => change({ work_dir: event.target.value })}
                />
                <datalist id={workDirList}>
                  {[...workDirs].slice(0, SUGGESTIONS).map((path) => (
                    <option key={path} value={path} />
                  ))}
                </datalist>
              </>
            )}
          </Field>
          <Field label={common.outDir} hint={t.outDirHint}>
            {(id) => (
              <Input
                id={id}
                className="font-mono"
                placeholder={defaultOutDir(form.work_dir) || t.outDirDefault}
                value={form.out_dir}
                onChange={(event) => change({ out_dir: event.target.value })}
              />
            )}
          </Field>
          <Checkbox
            label={t.force}
            hint={t.forceHint}
            checked={form.force}
            onChange={(force) => change({ force })}
          />
          {writing && <Notice tone="danger">{t.inUse(writing.id)}</Notice>}
          {mustChoose && <Notice tone="warning">{t.used(used.id)}</Notice>}
          <Field label={t.name} hint={t.nameHint}>
            {(id) => <Input id={id} value={form.name} onChange={(event) => change({ name: event.target.value })} />}
          </Field>
        </Group>

        <Group title={t.where}>
          <Field label={t.nodes} hint={picked > 0 ? t.pickedOnly(picked) : t.anyNode}>
            {() => <NodePicker picked={form.nodes} onChange={(nodes) => change({ nodes })} />}
          </Field>
          <div className="grid gap-3 sm:grid-cols-3">
            <CountField
              label={t.nodeCount}
              hint={picked > 0 ? t.nodeCountHint(picked) : undefined}
              error={nodeCountError}
              value={form.node_count}
              onChange={(node_count) => change({ node_count })}
            />
            <CountField
              label={t.pieces}
              hint={t.piecesHint}
              value={form.pieces}
              onChange={(pieces) => change({ pieces })}
            />
            <CountField
              label={t.workers}
              hint={t.workersHint}
              value={form.jobs}
              onChange={(jobs) => change({ jobs })}
            />
          </div>
        </Group>

        <Group title={t.how}>
          <Field label={common.priority} hint={t.priorityHint}>
            {(id) => (
              <PrioritySelect
                id={id}
                className="w-48"
                value={form.priority}
                onChange={(priority) => change({ priority })}
              />
            )}
          </Field>
          <Checkbox
            label={t.merge}
            hint={t.mergeHint}
            checked={form.merge}
            onChange={(merge) => change({ merge })}
          />
          {me.notify && (
            <Checkbox
              label={t.notify}
              hint={t.notifyHint}
              checked={form.notify}
              onChange={(notify) => change({ notify })}
            />
          )}
        </Group>
      </div>

      <div className="sticky bottom-0 flex flex-col gap-2 border-t border-border bg-card px-5 py-3">
        {submit.error && <Notice tone="danger">{t.failed(submit.error.message)}</Notice>}
        <div className="flex flex-wrap items-center gap-2">
          {/* 그대로 제출하면 실패하는 폼입니다. Enter 로 제출되지 않게 두 버튼 모두 `submit` 으로 만들지 않습니다. */}
          {mustChoose && (
            <>
              <Button disabled={blocked} onClick={() => send(true)}>
                {t.submitOver}
              </Button>
              <Button variant="outline" disabled={blocked} onClick={() => send(false)}>
                {t.submitKeep}
              </Button>
            </>
          )}
          {!mustChoose && (
            <Button type="submit" disabled={blocked}>
              {form.force ? t.submitOver : t.submit}
            </Button>
          )}
          <Button variant="outline" onClick={onClose}>
            {common.close}
          </Button>
          <span className="min-w-0 truncate text-meta text-muted-foreground">{t.runsAs(me.account)}</span>
        </div>
      </div>
    </form>
  );
}

/**
 * 작업을 제출하고 그 작업의 상세로 옮깁니다. 거절된 까닭은 알림으로 띄우지 않고 `error` 로 남깁니다. 알림은 곧 사라져서
 * 값을 고치는 동안 볼 수 없습니다.
 */
function useSubmit(onSubmitted: () => void) {
  const client = useQueryClient();
  const toast = useToast();
  return useMutation({
    mutationFn: api.submit,
    onSuccess: (job) => {
      onSubmitted();
      toast(pick(MESSAGES).submitted(job.id));
      go(jobPath(job.id), { replace: true });
    },
    onSettled: () => client.invalidateQueries(),
  });
}

/**
 * 이 산출물 폴더를 쓰는 작업입니다. `writing` 은 아직 끝나지 않은 작업입니다. 이때는 조정자가 제출을 거절합니다.
 * `used` 는 결과나 로그를 남기고 끝난 작업입니다.
 */
function jobsAt(outDir: string, recent: Job[], source?: Job): { writing?: Job; used?: Job } {
  const folder = folderKey(outDir);
  if (!folder) return {};
  const jobs = [...recent, ...(source ? [source] : [])]
    .filter((job) => folderKey(job.out_dir) === folder)
    .sort((a, b) => b.id - a.id);
  const writing = jobs.find((job) => !isEnded(job.state));
  return writing ? { writing } : { used: jobs.find((job) => job.started_at !== null) };
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <fieldset className="flex flex-col gap-3">
      <legend className="mb-3 text-meta font-semibold text-muted-foreground">{title}</legend>
      {children}
    </fieldset>
  );
}

interface CountFieldProps {
  label: string;
  hint?: string;
  error?: string;
  value: string;
  onChange: (value: string) => void;
}

function CountField({ value, onChange, ...field }: CountFieldProps) {
  return (
    <Field {...field}>
      {(id) => (
        <Input id={id} type="number" min={0} value={value} onChange={(event) => onChange(event.target.value)} />
      )}
    </Field>
  );
}
