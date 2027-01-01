// 조정자 API 가 주고받는 값입니다. 조정자의 `coordinator/views.py` 가 만드는 응답 가운데 화면이 쓰는 필드만 적습니다.
import type { Priority } from "@/lib/jobs";

export type JobState =
  | "queued"
  | "running"
  | "merging"
  | "finished"
  | "partial"
  | "failed"
  | "canceling"
  | "canceled"
  | "credential_required";

export type TaskState = "queued" | "dispatched" | "running" | "finished" | "failed" | "canceled";

export type NodeStatus =
  | "pending"
  | "available"
  | "busy"
  | "draining"
  | "offline"
  | "unreachable"
  | "mismatch"
  | "hpcpack"
  | "borrowing"
  | "returning";

/** 화면에 이름과 색으로 보이는 상태입니다. */
export type State = JobState | TaskState | NodeStatus;

export type AdminState = "online" | "draining" | "offline";

export interface Me {
  account: string;
  admin: boolean;
  version: string;
  notify: boolean;
}

export interface Task {
  id: number;
  kind: "plan" | "run" | "merge" | "retry";
  index: number;
  /** 이 태스크가 계산하는 계약 번호의 범위입니다. */
  slice: [number, number] | null;
  node: string;
  state: TaskState;
  hpc_label: string;
  attempt: number;
  exit_code: number | null;
  message: string;
  /** 노드가 이 태스크의 출력 전체를 남기는 파일입니다. */
  log: string;
  /** 그 출력의 끝부분입니다. */
  log_tail: string;
  /** `uju run` 이 알린 진행입니다(`끝난 수/전체 수`). */
  progress: string;
  started_at: number | null;
  ended_at: number | null;
}

export interface Job {
  id: number;
  name: string;
  owner: string;
  work_dir: string;
  out_dir: string;
  state: JobState;
  hpc_label: string;
  message: string;
  priority: Priority;
  node_count: number;
  nodes: string[];
  pieces: number;
  /** 노드 안에서 나눠 계산하는 프로세스의 수(`uju run -j`)입니다. `null` 이면 노드가 정합니다. */
  jobs: number | null;
  merge: boolean;
  uju_version: string;
  build_dir: string;
  runs_total: number;
  runs_done: number;
  percent: number | null;
  notify: boolean;
  created_at: number;
  started_at: number | null;
  ended_at: number | null;
}

export interface JobDetail extends Job {
  tasks: Task[];
}

export interface ClusterNode {
  name: string;
  status: NodeStatus;
  hpc_label: string;
  admin_state: AdminState;
  approved: boolean;
  key_storage: string;
  cores: number | null;
  memory_total: number | null;
  memory_available: number | null;
  uju_version: string;
  agent_version: string;
  last_seen: number | null;
  job_id: number | null;
  job_owner: string;
  task: string;
}

export interface AuditRow {
  id: number;
  ts: number;
  event: string;
  actor: string;
  node: string;
  owner: string;
  job_id: number | null;
  detail: string;
  alert: boolean;
}

export interface CredentialInfo {
  owner: string;
  registered: boolean;
  valid: boolean;
  reason: string;
  registered_at: number | null;
  last_used: number | null;
  nodes: string[];
  decrypts: AuditRow[];
}

export interface SubmitBody {
  work_dir: string;
  out_dir: string;
  name: string;
  node_count: number;
  nodes: string[];
  pieces: number;
  jobs: number;
  priority: Priority;
  merge: boolean;
  force: boolean;
  notify: boolean;
}
