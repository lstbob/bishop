import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { fileURLToPath } from 'node:url';
import { readFile, readdir, access, stat } from 'node:fs/promises';
import { homedir } from 'node:os';
import path from 'node:path';
import { mapRun, sortRuns } from './mapRun.mjs';

const run = promisify(execFile);
const TOML_PY = "import tomllib,json,sys; print(json.dumps(tomllib.load(open(sys.argv[1],'rb'))))";
export const BISHOP_DIR = process.env.BISHOP_DIR || path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const GH_TTL_MS = 60_000;
export const GH_CONCURRENCY = 4;

const expand = (p) => (p === '~' || p.startsWith('~/') ? path.join(homedir(), p.slice(1)) : p);

async function parseToml(file) {
  const { stdout } = await run('python3', ['-c', TOML_PY, expand(file)], { timeout: 10_000 });
  return JSON.parse(stdout);
}

export const CONFIG_PATH = process.env.BISHOP_CONFIG || '~/.config/bishop/config.toml';
const configCache = { key: '', includes: [], value: null };

async function mtimeKey(files) {
  const parts = [];
  for (const f of files) {
    try {
      const s = await stat(expand(f));
      parts.push(`${f}:${s.mtimeMs}:${s.size}`);
    } catch {
      parts.push(`${f}:missing`);
    }
  }
  return parts.join('|');
}

function defaultConfig(configError) {
  return {
    workdir: expand('~/.bishop'),
    triggerLabel: 'bishop',
    cloudRepo: process.env.BISHOP_CLOUD_REPO || null,
    cloudWorkflow: 'bishop-cloud.yml',
    repos: [],
    thresholds: { pauseAt: 0.7, warnAt: 0.6, idleProbeMinutes: 30 },
    configError,
  };
}

const configKey = async (file, includes) => `${await mtimeKey([file])}#${await mtimeKey(includes)}`;

export async function readConfig(file = CONFIG_PATH) {
  if (configCache.key === (await configKey(file, configCache.includes))) return configCache.value;
  const mainKey = await mtimeKey([file]);
  let main;
  try {
    main = await parseToml(file);
  } catch {
    const missing = mainKey.endsWith(':missing');
    const value = defaultConfig(
      missing ? `the config file ${file} is missing` : `the config file ${file} is not valid TOML`,
    );
    Object.assign(configCache, { key: `${mainKey}#`, includes: [], value });
    return value;
  }
  const base = path.dirname(path.resolve(expand(file)));
  const includes = (main.include ?? []).map((inc) => path.resolve(base, expand(inc)));
  const key = `${mainKey}#${await mtimeKey(includes)}`;
  const projects = [];
  const problems = [];
  for (const inc of includes) {
    try {
      const doc = await parseToml(inc);
      projects.push(...(doc.project ?? []));
    } catch {
      const missing = (await mtimeKey([inc])).endsWith(':missing');
      problems.push(`the include file ${inc} is ${missing ? 'missing' : 'not valid TOML'}`);
    }
  }
  const repos = new Set();
  for (const p of projects) for (const r of p.repos ?? []) repos.add(r.includes('/') ? r : `${p.owner}/${r}`);
  const notifyRepo = main.notify?.github_repo;
  if (notifyRepo) repos.add(notifyRepo);
  const value = {
    workdir: expand(main.factory?.workdir ?? '~/.bishop'),
    triggerLabel: main.factory?.trigger_label ?? 'bishop',
    cloudRepo: process.env.BISHOP_CLOUD_REPO || main.notify?.github_repo || main.improve?.harness_repo || null,
    cloudWorkflow: 'bishop-cloud.yml',
    repos: [...repos],
    thresholds: {
      pauseAt: main.limits?.usage_pause_at ?? 0.7,
      warnAt: main.limits?.usage_warn_at ?? 0.6,
      idleProbeMinutes: main.limits?.usage_idle_probe_minutes ?? 30,
    },
    configError: problems.join('; ') || null,
  };
  Object.assign(configCache, { key, includes, value });
  return value;
}

async function readJson(file) {
  try {
    return JSON.parse(await readFile(file, 'utf8'));
  } catch {
    return null;
  }
}

export const readUsage = (workdir) => readJson(path.join(workdir, 'usage.json'));

export const readPause = (workdir) => readJson(path.join(workdir, 'pause.json'));

export async function runBishop(args, timeout = 60_000) {
  try {
    const { stdout, stderr } = await run('python3', ['-m', 'bishop', ...args], {
      cwd: BISHOP_DIR,
      timeout,
    });
    return { ok: true, code: 0, output: `${stdout}${stderr}`.slice(-2000) };
  } catch (err) {
    return {
      ok: false,
      code: typeof err.code === 'number' ? err.code : null,
      output: `${err.stdout ?? ''}${err.stderr ?? ''}`.slice(-2000) || String(err.message ?? err).slice(-2000),
    };
  }
}

export async function readRuns(workdir) {
  const dir = path.join(workdir, 'runs');
  let entries = [];
  try {
    entries = await readdir(dir);
  } catch {
    return [];
  }
  const runs = [];
  for (const e of entries) {
    try {
      const state = JSON.parse(await readFile(path.join(dir, e, 'state.json'), 'utf8'));
      runs.push({ ...mapRun(state), source: 'local' });
    } catch {
      continue;
    }
  }
  return sortRuns(runs);
}

export async function circuitOpen(workdir) {
  try {
    await access(path.join(workdir, 'circuit-open'));
    return true;
  } catch {
    return false;
  }
}

const ledgerCache = { key: '', total: 0 };

export async function readLedger(workdir) {
  const d = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  const today = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const file = path.join(workdir, 'ledger.jsonl');
  let total = 0;
  try {
    const st = await stat(file);
    const key = `${file}:${st.mtimeMs}:${st.size}:${today}`;
    if (ledgerCache.key === key) return ledgerCache.total;
    const text = await readFile(file, 'utf8');
    for (const line of text.split('\n')) {
      if (!line.trim()) continue;
      try {
        const row = JSON.parse(line);
        if (String(row.at).startsWith(today)) total += Number(row.cost_usd) || 0;
      } catch {
        continue;
      }
    }
    ledgerCache.key = key;
    ledgerCache.total = total;
  } catch {
    return 0;
  }
  return total;
}

export async function readWatcher() {
  const props = {};
  try {
    const { stdout } = await run('systemctl', [
      '--user', 'show', 'bishop-watch', '-p', 'ActiveState,SubState,MainPID,ActiveEnterTimestamp',
    ]);
    for (const line of stdout.split('\n')) {
      const i = line.indexOf('=');
      if (i > 0) props[line.slice(0, i)] = line.slice(i + 1);
    }
  } catch {
    return { activeState: 'unknown', subState: 'unknown', mainPid: null, since: null };
  }
  return {
    activeState: props.ActiveState ?? 'unknown',
    subState: props.SubState ?? 'unknown',
    mainPid: Number(props.MainPID) || null,
    since: props.ActiveEnterTimestamp || null,
  };
}

export async function readProcesses() {
  const uid = process.getuid();
  const file = `/sys/fs/cgroup/user.slice/user-${uid}.slice/user@${uid}.service/app.slice/bishop-watch.service/cgroup.procs`;
  let pids = [];
  try {
    pids = (await readFile(file, 'utf8')).split('\n').map((s) => s.trim()).filter((s) => /^\d+$/.test(s));
  } catch {
    return [];
  }
  if (!pids.length) return [];
  let stdout = '';
  try {
    ({ stdout } = await run('ps', ['-o', 'pid=,etimes=,args=', '-p', pids.join(',')]));
  } catch (err) {
    stdout = err.stdout ?? '';
  }
  return stdout
    .split('\n')
    .map((l) => l.trim())
    .filter(Boolean)
    .map((l) => {
      const m = l.match(/^(\d+)\s+(\d+)\s+(.*)$/);
      return m ? { pid: Number(m[1]), elapsedSec: Number(m[2]), args: m[3].slice(0, 300) } : null;
    })
    .filter(Boolean);
}

export async function readLog() {
  try {
    const { stdout } = await run(
      'journalctl',
      ['--user', '-u', 'bishop-watch', '-n', '150', '-o', 'short-iso', '--no-pager'],
      { maxBuffer: 4 * 1024 * 1024 },
    );
    return stdout.split('\n').filter(Boolean);
  } catch (err) {
    return [`journalctl failed: ${err.message}`];
  }
}

const reduceChecks = (rollup) => {
  if (!Array.isArray(rollup) || !rollup.length) return 'none';
  const bad = new Set(['FAILURE', 'CANCELLED', 'TIMED_OUT']);
  if (rollup.some((c) => bad.has(c.conclusion) || bad.has(c.state))) return 'failure';
  if (rollup.some((c) => (c.status && c.status !== 'COMPLETED') || c.state === 'PENDING')) return 'pending';
  return 'success';
};

export async function gh(args) {
  const { stdout } = await run('gh', args, { timeout: 30_000, maxBuffer: 8 * 1024 * 1024 });
  return JSON.parse(stdout);
}

export async function ghText(args) {
  const { stdout } = await run('gh', args, { timeout: 30_000, maxBuffer: 16 * 1024 * 1024 });
  return stdout;
}

async function readRepo(repo, triggerLabel) {
  try {
    const [issues, prs, runs] = await Promise.all([
      gh(['issue', 'list', '-R', repo, '--state', 'open', '--limit', '100', '--json', 'number,title,labels,url,updatedAt']),
      gh(['pr', 'list', '-R', repo, '--state', 'open', '--limit', '50', '--json', 'number,title,headRefName,baseRefName,url,isDraft,updatedAt,statusCheckRollup']),
      gh(['run', 'list', '-R', repo, '--limit', '20', '--json', 'databaseId,name,status,conclusion,headBranch,event,createdAt,url']),
    ]);
    const active = new Set(['in_progress', 'queued', 'waiting']);
    const keptRuns = [];
    let completed = 0;
    for (const r of runs) {
      if (active.has(r.status)) keptRuns.push(r);
      else if (r.status === 'completed' && completed < 5) {
        completed += 1;
        keptRuns.push(r);
      }
    }
    return {
      repo,
      issues: issues
        .filter((i) => (i.labels ?? []).some((l) => l.name === triggerLabel || l.name.startsWith('bishop:')))
        .map((i) => ({ ...i, labels: i.labels.map((l) => l.name) })),
      prs: prs.map(({ statusCheckRollup, ...p }) => ({ ...p, checks: reduceChecks(statusCheckRollup) })),
      runs: keptRuns,
    };
  } catch (err) {
    return { repo, issues: [], prs: [], runs: [], error: String(err.stderr || err.message).slice(0, 300) };
  }
}

export async function mapLimit(items, limit, fn) {
  const results = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const n = next++;
      results[n] = await fn(items[n]);
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, items.length) }, worker));
  return results;
}

let ghCache = null;

export async function readGithub(config) {
  const now = Date.now();
  if (ghCache && ghCache.expires > now) return ghCache.value;
  const results = await mapLimit(config.repos, GH_CONCURRENCY, (repo) => readRepo(repo, config.triggerLabel));
  results.sort((a, b) => a.repo.localeCompare(b.repo));
  const value = {
    generatedAt: new Date(now).toISOString(),
    cachedUntil: new Date(now + GH_TTL_MS).toISOString(),
    repos: results,
  };
  ghCache = { value, expires: now + GH_TTL_MS };
  return value;
}
