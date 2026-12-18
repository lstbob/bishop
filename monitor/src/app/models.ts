export type NodeStatus = 'passed' | 'running' | 'slow' | 'failed' | 'waiting';

export interface NodeState {
  status: NodeStatus;
  visits: number;
  seconds: number;
}

export interface GraphLoop {
  from: string;
  to: string;
  label: string;
}

export interface StageGraph {
  nodes: string[];
  loops: GraphLoop[];
}

export interface RunView {
  ref: string;
  owner: string;
  repo: string;
  number: number;
  stage: string | null;
  group: string;
  node: string | null;
  branch: string | null;
  pr: number | null;
  reviewRound: number;
  ciRound: number;
  costUsd: number;
  lastNote: string | null;
  stopText: string | null;
  ciUrl: string | null;
  heldFiles: string[];
  prs: { repo: string; number: number; url: string }[];
  startedAt: string | null;
  finishedAt: string | null;
  updatedAt: string | null;
  resumeAfter: string | null;
  issueUrl: string;
  nodes: Record<string, NodeState>;
  source?: 'local' | 'cloud';
}

export interface Watcher {
  activeState: string;
  subState: string;
  mainPid: number | null;
  since: string | null;
}

export interface ProcessInfo {
  pid: number;
  elapsedSec: number;
  args: string;
}

export interface UsageWindow {
  name: string;
  utilization: number;
  resets_at: number;
}

export interface Usage {
  at: string;
  windows: UsageWindow[];
}

export interface PauseState {
  status: 'ok' | 'warn' | 'paused' | 'approved';
  window?: string;
  utilization?: number;
  resets_at?: number;
  reason?: string;
  since?: string;
  approved_until?: string;
  manual?: boolean;
  notified_refs?: string[];
}

export interface Thresholds {
  pauseAt: number;
  warnAt: number;
  idleProbeMinutes: number;
}

export interface ControlResult {
  ok: boolean;
  output: string;
}

export interface LocalData {
  generatedAt: string;
  watcher: Watcher;
  circuitOpen: boolean;
  costToday: number;
  processes: ProcessInfo[];
  runs: RunView[];
  usage: Usage | null;
  pause: PauseState | null;
  thresholds: Thresholds;
  graph: StageGraph;
  configError?: string | null;
}

export interface GhIssue {
  number: number;
  title: string;
  labels: string[];
  url: string;
  updatedAt: string;
}

export interface GhPr {
  number: number;
  title: string;
  headRefName: string;
  baseRefName: string;
  url: string;
  isDraft: boolean;
  updatedAt: string;
  checks: 'failure' | 'pending' | 'success' | 'none';
}

export interface GhRun {
  databaseId: number;
  name: string;
  status: string;
  conclusion: string | null;
  headBranch: string;
  event: string;
  createdAt: string;
  url: string;
}

export interface GhRepo {
  repo: string;
  issues: GhIssue[];
  prs: GhPr[];
  runs: GhRun[];
  error?: string;
}

export interface GithubData {
  generatedAt: string;
  cachedUntil: string;
  repos: GhRepo[];
}

export interface LogData {
  lines: string[];
}

export interface CloudRun {
  id: number;
  status: string;
  event: string;
  createdAt: string;
  url: string;
}

export interface CloudLast {
  id: number;
  conclusion: string | null;
  event: string;
  updatedAt: string;
  url: string;
}

export interface CloudWatcher {
  state: 'active' | 'queued' | 'stopped';
  run: CloudRun | null;
  last: CloudLast | null;
}

export interface CloudItem {
  ref: string;
  repo: string;
  number: number;
  title: string;
  url: string;
  state: string;
  labels: string[];
  updatedAt: string;
  pr: { number: number; url: string; checks: GhPr['checks'] } | null;
  run: RunView | null;
}

export interface CloudData {
  generatedAt: string;
  repo: string | null;
  watcher: CloudWatcher;
  step: string | null;
  items: CloudItem[];
  log: string[];
  graph: StageGraph;
  error: string | null;
}
