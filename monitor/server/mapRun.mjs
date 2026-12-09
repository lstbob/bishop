const GROUP_ORDER = ['Working', 'Needs human', 'Ready to merge', 'Failed', 'Waiting', 'Done'];
const DONE_STAGES = new Set(['done', 'merged', 'released', 'closed']);

export function groupOf(stage, awaitingMerge = false) {
  if (awaitingMerge) return 'Ready to merge';
  if (stage === 'needs_human') return 'Needs human';
  if (stage === 'failed') return 'Failed';
  if (stage === 'waiting') return 'Waiting';
  if (DONE_STAGES.has(stage)) return 'Done';
  return 'Working';
}

export const SLOW_MINUTES = { default: 15, spec: 20, tests_first: 30, converge: 60, review: 20, security_review: 20, ci: 40, ci_fix: 30 };

export function shortReason(text, limit = 160) {
  const flat = String(text).split(/\s+/).filter(Boolean).join(' ');
  if (flat.length <= limit) return flat;
  const end = flat.indexOf('. ');
  if (end !== -1 && end + 1 <= limit) return flat.slice(0, end + 1);
  let cut = flat.lastIndexOf(' ', limit - 2);
  if (cut <= 0) cut = limit - 1;
  return flat.slice(0, cut) + '…';
}

const seconds = (from, to) => (from && to ? (new Date(to) - new Date(from)) / 1000 : 0);

export function nodeStates(state, now = new Date()) {
  const history = Array.isArray(state.history) ? state.history : [];
  const states = {};
  let prevAt = state.started_at ?? null;
  for (const h of history) {
    if (!h || !h.at) continue;
    if (h.node) {
      const s = (states[h.node] ??= { status: 'passed', visits: 0, seconds: 0 });
      s.visits += 1;
      s.status = 'passed';
      if (prevAt) s.seconds += seconds(prevAt, h.at);
    }
    prevAt = h.at;
  }
  const current = state.node && state.node !== 'END' ? state.node : null;
  if (!current) return states;
  const s = (states[current] ??= { status: 'passed', visits: 0, seconds: 0 });
  const last = history.length ? history[history.length - 1] : null;
  const since = last?.at ?? state.started_at ?? null;
  const elapsed = seconds(since, now);
  const group = groupOf(state.stage);
  if (group === 'Working') {
    s.status = elapsed / 60 > (SLOW_MINUTES[current] ?? SLOW_MINUTES.default) ? 'slow' : 'running';
    s.seconds = elapsed;
  } else if (group === 'Needs human' || group === 'Failed') {
    s.status = 'failed';
  } else if (group === 'Waiting') {
    s.status = 'waiting';
  }
  return states;
}

function finishedAt(state, history) {
  if (!DONE_STAGES.has(state.stage)) return null;
  const done = history.filter((h) => h && h.at && DONE_STAGES.has(h.stage));
  return done.length ? done[done.length - 1].at : (history[history.length - 1]?.at ?? null);
}

export function mapRun(state, now = new Date()) {
  const history = Array.isArray(state.history) ? state.history : [];
  const withNote = history.filter((h) => h && h.note);
  const last = history.length ? history[history.length - 1] : null;
  const owner = state.owner;
  const repo = state.repo;
  const number = state.number;
  const note = withNote.length ? withNote[withNote.length - 1].note : null;
  const stopText = state.stop_text || (note && note.length > 160 ? note : null);
  return {
    ref: `${owner}/${repo}#${number}`,
    owner,
    repo,
    number,
    stage: state.stage ?? null,
    group: groupOf(state.stage, state.awaiting_merge === true),
    node: state.node ?? null,
    branch: state.branch ?? null,
    pr: state.pr ?? null,
    reviewRound: state.review_round ?? 0,
    ciRound: state.ci_round ?? 0,
    costUsd: state.cost_usd ?? 0,
    lastNote: note === null ? null : shortReason(note),
    stopText,
    ciUrl: state.ci_url || null,
    heldFiles: state.held_files || [],
    prs: Object.entries(state.prs || {}).map(([prRepo, prNumber]) => ({
      repo: prRepo,
      number: prNumber,
      url: `https://github.com/${owner}/${prRepo}/pull/${prNumber}`,
    })),
    startedAt: state.started_at ?? null,
    finishedAt: finishedAt(state, history),
    updatedAt: last?.at ?? state.started_at ?? null,
    resumeAfter: state.resume_after ?? null,
    issueUrl: `https://github.com/${owner}/${repo}/issues/${number}`,
    nodes: nodeStates(state, now),
  };
}

export function sortRuns(runs) {
  return [...runs].sort((a, b) => {
    const g = GROUP_ORDER.indexOf(a.group) - GROUP_ORDER.indexOf(b.group);
    if (g !== 0) return g;
    return (Date.parse(b.updatedAt ?? '') || 0) - (Date.parse(a.updatedAt ?? '') || 0);
  });
}
