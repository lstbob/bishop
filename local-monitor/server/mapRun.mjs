const GROUP_ORDER = ['Working', 'Needs human', 'Failed', 'Waiting', 'Done'];
const DONE_STAGES = new Set(['done', 'merged', 'released', 'closed']);

export function groupOf(stage) {
  if (stage === 'needs_human') return 'Needs human';
  if (stage === 'failed') return 'Failed';
  if (stage === 'waiting') return 'Waiting';
  if (DONE_STAGES.has(stage)) return 'Done';
  return 'Working';
}

export function mapRun(state) {
  const history = Array.isArray(state.history) ? state.history : [];
  const withNote = history.filter((h) => h && h.note);
  const last = history.length ? history[history.length - 1] : null;
  const owner = state.owner;
  const repo = state.repo;
  const number = state.number;
  return {
    ref: `${owner}/${repo}#${number}`,
    owner,
    repo,
    number,
    stage: state.stage ?? null,
    group: groupOf(state.stage),
    node: state.node ?? null,
    branch: state.branch ?? null,
    pr: state.pr ?? null,
    reviewRound: state.review_round ?? 0,
    ciRound: state.ci_round ?? 0,
    costUsd: state.cost_usd ?? 0,
    lastNote: withNote.length ? withNote[withNote.length - 1].note : null,
    updatedAt: last?.at ?? state.started_at ?? null,
    resumeAfter: state.resume_after ?? null,
    issueUrl: `https://github.com/${owner}/${repo}/issues/${number}`,
  };
}

export function sortRuns(runs) {
  return [...runs].sort((a, b) => {
    const g = GROUP_ORDER.indexOf(a.group) - GROUP_ORDER.indexOf(b.group);
    if (g !== 0) return g;
    return String(b.updatedAt ?? '').localeCompare(String(a.updatedAt ?? ''));
  });
}
