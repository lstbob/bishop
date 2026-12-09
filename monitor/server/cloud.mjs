import { gh, ghText, mapLimit, readRuns, GH_CONCURRENCY } from './sources.mjs';
import { mapRun, sortRuns } from './mapRun.mjs';

export const CLOUD_STATES = [
  ['bishop:in-progress', 'Working'],
  ['bishop:paused', 'Paused'],
  ['bishop:spec-review', 'Spec review'],
  ['bishop:needs-human', 'Needs human'],
  ['bishop:failed', 'Failed'],
  ['bishop:ready', 'Ready to merge'],
];

const CLOUD_TTL_MS = 30_000;
const DONE_TTL_MS = 120_000;
const DONE_DAYS = 7;
const DONE_LABEL = 'bishop:merged';
const LOG_LINE_RE = /^\d{4}-\d\d-\d\dT[\d:.]+Z (\d\d:\d\d:\d\d .*)$/;
const STATE_RE = /<!-- bishop:state (.*?) -->/s;

export function cloudWatcher(runs) {
  const open = runs.find((r) => r.status !== 'completed');
  const done = runs.find((r) => r.status === 'completed');
  const run = open
    ? { id: open.id, status: open.status, event: open.event, createdAt: open.created_at, url: open.html_url }
    : null;
  const last = done
    ? { id: done.id, conclusion: done.conclusion, event: done.event, updatedAt: done.updated_at, url: done.html_url }
    : null;
  const state = run ? (run.status === 'in_progress' ? 'active' : 'queued') : 'stopped';
  return { state, run, last };
}

export function parseCloudLog(text, limit = 150) {
  const lines = text.replace(/^\uFEFF/, '').split('\n');
  const kept = [];
  for (const line of lines) {
    const m = line.replace(/\r$/, '').match(LOG_LINE_RE);
    if (m) kept.push(m[1]);
  }
  return kept.slice(-limit);
}

export function parseStateComment(body) {
  const m = String(body ?? '').match(STATE_RE);
  if (!m) return null;
  try {
    const state = JSON.parse(m[1]);
    return state && typeof state === 'object' && !Array.isArray(state) ? state : null;
  } catch {
    return null;
  }
}

export function cloudItems(repos, triggerLabel) {
  const items = [];
  for (const { repo, issues, prs } of repos) {
    for (const issue of issues) {
      const { number, title, labels, url, updatedAt } = issue;
      if (labels.includes('bishop:local')) continue;
      const hit = CLOUD_STATES.find(([label]) => labels.includes(label));
      const state = hit ? hit[1] : labels.includes(triggerLabel) ? 'Queued' : null;
      if (!state) continue;
      const branch = new RegExp('^(feature|bugfix)/' + number + '-');
      const found = prs.find((p) => branch.test(p.headRefName));
      const pr = found ? { number: found.number, url: found.url, checks: found.checks } : null;
      items.push({ ref: `${repo}#${number}`, repo, number, title, url, state, labels, updatedAt, pr, run: null });
    }
  }
  return items.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
}

const time = (r) => Date.parse(r?.updatedAt ?? '') || 0;

export function cloudWins(item, localRun) {
  return Boolean(item.run) && time(item.run) > time(localRun);
}

function openLocalRuns(localRuns) {
  return new Map(localRuns.filter((r) => r.group !== 'Done').map((r) => [r.ref, r]));
}

export function visibleCloudItems(items, localRuns) {
  const local = openLocalRuns(localRuns);
  return items.filter((i) => !local.has(i.ref) || cloudWins(i, local.get(i.ref)));
}

export function hideStaleLocal(localRuns, items) {
  const byRef = new Map(items.map((i) => [i.ref, i]));
  return localRuns.filter((r) => r.group === 'Done' || !byRef.has(r.ref) || !cloudWins(byRef.get(r.ref), r));
}

let cloudCache = null;
let openCache = null;

async function readOpenItems(config, github, now) {
  if (openCache && openCache.expires > now) return openCache.items;
  const base = cloudItems(github.repos, config.triggerLabel);
  const items = await Promise.all(base.map(async (i) => ({ ...i, run: await readItemRun(i) })));
  openCache = { items, expires: now + CLOUD_TTL_MS };
  return items;
}
let logCache = { id: null, lines: [] };

export function clearCloudCache() {
  cloudCache = null;
}

async function readCloudLog(config, id) {
  if (logCache.id === id) return logCache.lines;
  try {
    const text = await ghText(['run', 'view', String(id), '-R', config.cloudRepo, '--log']);
    const stripped = text
      .split('\n')
      .map((line) => {
        const first = line.indexOf('\t');
        const second = first < 0 ? -1 : line.indexOf('\t', first + 1);
        return second < 0 ? line : line.slice(second + 1);
      })
      .join('\n');
    logCache = { id, lines: parseCloudLog(stripped) };
    return logCache.lines;
  } catch {
    return [];
  }
}

const TRUSTED_ASSOCIATIONS = new Set(['OWNER', 'MEMBER', 'COLLABORATOR']);

export function pickState(comments) {
  for (let n = comments.length - 1; n >= 0; n--) {
    if (!TRUSTED_ASSOCIATIONS.has(comments[n].author_association)) continue;
    const state = parseStateComment(comments[n].body);
    if (state) return state;
  }
  return null;
}

async function readItemRun(item) {
  try {
    const comments = await gh(['api', `repos/${item.repo}/issues/${item.number}/comments?per_page=100`]);
    const state = pickState(comments);
    return state ? mapRun(state) : null;
  } catch {
    return null;
  }
}

let doneCache = null;
let doneLoading = null;
const doneRuns = new Map();

export function readCloudDone(config, now = Date.now()) {
  if ((!doneCache || doneCache.expires <= now) && !doneLoading) {
    doneLoading = loadCloudDone(config, now)
      .then((value) => {
        doneCache = { value, expires: Date.now() + DONE_TTL_MS };
      })
      .catch(() => {})
      .finally(() => {
        doneLoading = null;
      });
  }
  return doneCache?.value ?? [];
}

async function loadCloudDone(config, now) {
  const since = new Date(now - DONE_DAYS * 86_400_000).toISOString().slice(0, 10);
  const lists = await mapLimit(config.repos, GH_CONCURRENCY, async (repo) => {
    try {
      const issues = await gh(['issue', 'list', '-R', repo, '--state', 'closed', '--label', DONE_LABEL,
        '--search', `closed:>=${since}`, '--limit', '50', '--json', 'number,closedAt']);
      return issues.map((i) => ({ repo, number: i.number, closedAt: i.closedAt }));
    } catch {
      return [];
    }
  });
  const runs = await mapLimit(lists.flat(), GH_CONCURRENCY, async (item) => {
    const key = `${item.repo}#${item.number}@${item.closedAt}`;
    if (doneRuns.has(key)) return doneRuns.get(key);
    const run = await readItemRun(item);
    if (run) doneRuns.set(key, run);
    return run;
  });
  return runs.filter((r) => r && r.group === 'Done').map((r) => ({ ...r, source: 'cloud' }));
}

export function mergeRuns(local, cloud) {
  const byRef = new Map(local.map((r) => [r.ref, r]));
  for (const r of cloud) {
    const mine = byRef.get(r.ref);
    if (!mine || time(r) > time(mine)) byRef.set(r.ref, r);
  }
  return sortRuns([...byRef.values()]);
}

export async function readAllRuns(config) {
  const local = hideStaleLocal(await readRuns(config.workdir), openCache?.items ?? []);
  return mergeRuns(local, readCloudDone(config));
}

async function readStep(config, id) {
  try {
    const data = await gh(['api', `repos/${config.cloudRepo}/actions/runs/${id}/jobs`]);
    const step = (data.jobs?.[0]?.steps ?? []).find((s) => s.status === 'in_progress');
    return step?.name ?? null;
  } catch {
    return null;
  }
}

export async function readCloud(config, localRuns, github, graph) {
  const empty = { state: 'stopped', run: null, last: null };
  if (!config.cloudRepo) {
    return {
      generatedAt: new Date().toISOString(),
      repo: null,
      watcher: empty,
      step: null,
      items: [],
      log: [],
      graph,
      error: 'No cloud repository in the config.',
    };
  }
  const now = Date.now();
  if (cloudCache && cloudCache.expires > now) return cloudCache.value;
  const items = visibleCloudItems(await readOpenItems(config, github, now), localRuns);
  let data;
  try {
    data = await gh(['api', `repos/${config.cloudRepo}/actions/workflows/${config.cloudWorkflow}/runs?per_page=10`]);
  } catch (err) {
    return {
      generatedAt: new Date().toISOString(),
      repo: config.cloudRepo,
      watcher: empty,
      step: null,
      items,
      log: [],
      graph,
      error: String(err.stderr || err.message).slice(0, 300),
    };
  }
  const watcher = cloudWatcher(data.workflow_runs ?? []);
  const step = watcher.run ? await readStep(config, watcher.run.id) : null;
  const log = watcher.last ? await readCloudLog(config, watcher.last.id) : [];
  const value = {
    generatedAt: new Date().toISOString(),
    repo: config.cloudRepo,
    watcher,
    step,
    items,
    log,
    graph,
    error: null,
  };
  cloudCache = { value, expires: now + CLOUD_TTL_MS };
  return value;
}

export async function startCloud(config) {
  try {
    await ghText(['workflow', 'run', config.cloudWorkflow, '-R', config.cloudRepo]);
    return { ok: true, output: 'The cloud watcher starts in a few seconds.' };
  } catch (err) {
    return { ok: false, output: String(err.stderr || err.message).slice(0, 300) };
  }
}
