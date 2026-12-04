export type Activity =
  | "idle"
  | "running"
  | "stopping"
  | "other_topic"
  | "stale"
  | "unknown";
export type Role = "expert" | "executor" | "expert_finalize" | "expert_revise";
export type Excerpt = {
  title: string;
  title_truncated: boolean;
  text: string;
  truncated: boolean;
  empty: boolean;
};
export type Material = {
  name: string;
  path: string;
  excerpt?: Excerpt;
  sections?: Excerpt[];
};
export type Topic = {
  topic: string;
  status?: string;
  max_rounds?: number;
  completed_rounds?: number;
  reviewed_rounds?: number | null;
  pending_verdict?: boolean | null;
  baseline_ref?: string | null;
  handoff?: string | null;
  verdict?: { decision: "accept" | "reject"; reason: string } | null;
  policy_state?: Record<string, unknown>;
  current_round?: number;
  next_action?: string;
  activity?: Activity;
  active_topic?: string | null;
  execution_lock_held?: boolean | null;
  publishing?: boolean;
  debug_probes?: boolean;
  probe_breakpoint?: boolean;
  execution?: {
    id: string;
    role: Role;
    round: number;
    started_at: string;
  } | null;
  error?: string;
};
export type WorkerAttempt = {
  id: string;
  role: Role;
  repair: boolean;
  prompt: Material;
  log: Material;
  trace: Material | null;
  receipt: Material;
  drafts: Material[];
  published: Material[];
};
export type Round = {
  number: number;
  completed: boolean;
  materials: Material[];
  logs: (Material & { role: Role })[];
  attempts: WorkerAttempt[];
  latest_attempt: string | null;
};
export type TopicDetail = Topic & {
  current_probe?: Material | null;
  rounds: Round[];
  materials: Material[];
};
export type Overview = {
  project: string;
  demo: boolean;
  control: boolean;
  topics: Topic[];
};
export type Content = {
  file_id?: string;
  path: string;
  text: string;
  offset: number;
  next_offset: number;
  more: boolean;
};
export type AgentEvent = {
  seq: number;
  ts: string;
  kind: string;
  title: string;
  status: string;
  detail: string | null;
};
export type EventBatch = {
  stream: string | null;
  reset: boolean;
  events: AgentEvent[];
  next_seq: number;
  more: boolean;
  diagnostic: string | null;
};
