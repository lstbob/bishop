import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  readConfig, readWatcher, readProcesses, readLog, readLedger, circuitOpen, readGithub,
  readUsage, readPause, runBishop,
} from './sources.mjs';
import { readGraph } from './graph.mjs';
import { readCloud, clearCloudCache, startCloud, readAllRuns } from './cloud.mjs';
import { checkPost, isValidRef } from './guards.mjs';
import { peerGuard, tableReadable } from './peer.mjs';

const PORT = Number(process.env.BISHOP_MONITOR_PORT) || 4310;
const HOST = '127.0.0.1';
const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../dist/bishop-monitor/browser');
const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.ico': 'image/x-icon',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.txt': 'text/plain; charset=utf-8',
};

const MAX_BODY = 4096;
const READONLY = process.env.BISHOP_MONITOR_READONLY === '1';
const ALLOW_ANY_USER = process.env.BISHOP_MONITOR_ALLOW_ANY_LOCAL_USER === '1';
const allowedPeer = peerGuard({ ownerUid: process.getuid?.(), allowAny: ALLOW_ANY_USER });

const allowedHosts = new Set([`127.0.0.1:${PORT}`, `localhost:${PORT}`]);

function sendJson(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
  res.end(JSON.stringify(body));
}

async function api(pathname, res) {
  if (pathname === '/api/local') {
    const config = await readConfig();
    const [watcher, open, costToday, processes, runs, usage, pause, graph] = await Promise.all([
      readWatcher(),
      circuitOpen(config.workdir),
      readLedger(config.workdir),
      readProcesses(),
      readAllRuns(config),
      readUsage(config.workdir),
      readPause(config.workdir),
      readGraph(),
    ]);
    return sendJson(res, 200, {
      generatedAt: new Date().toISOString(),
      watcher,
      circuitOpen: open,
      costToday,
      processes,
      runs,
      usage,
      pause,
      thresholds: config.thresholds,
      graph,
      configError: config.configError,
    });
  }
  if (pathname === '/api/github') {
    return sendJson(res, 200, await readGithub(await readConfig()));
  }
  if (pathname === '/api/cloud') {
    const config = await readConfig();
    const [runs, github, graph] = await Promise.all([readAllRuns(config), readGithub(config), readGraph()]);
    return sendJson(res, 200, await readCloud(config, runs, github, graph));
  }
  if (pathname === '/api/log') {
    return sendJson(res, 200, { lines: await readLog() });
  }
  return sendJson(res, 404, { error: 'not found' });
}

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function readBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', (c) => {
      size += c.length;
      if (size > MAX_BODY) {
        reject(new HttpError(413, 'body too large'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

async function post(pathname, req, res) {
  if (READONLY) return sendJson(res, 403, { error: 'read-only mode' });
  const denied = checkPost(req.headers, PORT);
  if (denied) return sendJson(res, 403, { error: denied });
  const routes = { '/api/runs/stop': null, '/api/runs/resume': null, '/api/pause': ['pause'], '/api/approve': ['approve'], '/api/usage/refresh': ['usage', '--refresh'], '/api/cloud/start': null };
  if (!(pathname in routes)) return sendJson(res, 404, { error: 'not found' });
  let args = routes[pathname];
  if (pathname === '/api/runs/stop' || pathname === '/api/runs/resume') {
    let body;
    try {
      body = JSON.parse(await readBody(req));
    } catch (err) {
      if (err instanceof HttpError) throw err;
      return sendJson(res, 400, { error: 'invalid JSON' });
    }
    if (!isValidRef(body?.ref)) return sendJson(res, 400, { error: 'invalid ref' });
    args = [pathname === '/api/runs/stop' ? 'stop' : 'resume', body.ref];
  }
  if (pathname === '/api/cloud/start') {
    const config = await readConfig();
    if (!config.cloudRepo) return sendJson(res, 400, { error: 'no cloud repository' });
    const started = await startCloud(config);
    if (started.ok) clearCloudCache();
    return sendJson(res, started.ok ? 200 : 500, started);
  }
  const result = await runBishop(args, pathname === '/api/usage/refresh' ? 150_000 : undefined);
  return sendJson(res, result.ok ? 200 : 500, { ok: result.ok, output: result.output });
}

async function serveStatic(pathname, res) {
  let rel;
  try {
    rel = decodeURIComponent(pathname);
  } catch {
    res.writeHead(400).end();
    return;
  }
  if (rel.includes('\0')) {
    res.writeHead(400).end();
    return;
  }
  let file = path.resolve(ROOT, '.' + path.posix.normalize('/' + rel));
  if (file !== ROOT && !file.startsWith(ROOT + path.sep)) {
    res.writeHead(403).end();
    return;
  }
  try {
    const s = await stat(file);
    if (s.isDirectory()) file = path.join(file, 'index.html');
    await stat(file);
  } catch {
    file = path.join(ROOT, 'index.html');
  }
  try {
    const data = await readFile(file);
    res.writeHead(200, { 'content-type': MIME[path.extname(file)] ?? 'application/octet-stream' });
    res.end(data);
  } catch {
    res.writeHead(404, { 'content-type': 'text/plain' }).end('not built: run ng build');
  }
}

const server = http.createServer(async (req, res) => {
  if (!allowedHosts.has(req.headers.host ?? '')) {
    res.writeHead(403, { 'content-type': 'text/plain' }).end('forbidden host');
    return;
  }
  if (!(await allowedPeer(req.socket))) {
    res.writeHead(403, { 'content-type': 'text/plain' }).end('forbidden user');
    return;
  }
  const { pathname } = new URL(req.url ?? '/', `http://${HOST}:${PORT}`);
  if (req.method === 'POST') {
    try {
      await post(pathname, req, res);
    } catch (err) {
      if (!res.headersSent) sendJson(res, err.status ?? 500, { error: String(err.message ?? err) });
    }
    return;
  }
  if (req.method !== 'GET') {
    res.writeHead(405, { allow: 'GET, POST' }).end();
    return;
  }
  try {
    if (pathname === '/api' || pathname.startsWith('/api/')) await api(pathname, res);
    else await serveStatic(pathname, res);
  } catch (err) {
    sendJson(res, 500, { error: String(err.message ?? err) });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`bishop-monitor listening on http://${HOST}:${PORT}`);
  if (!ALLOW_ANY_USER) {
    tableReadable().then((ok) => {
      if (!ok) console.error('bishop-monitor: cannot read /proc/net/tcp, so it rejects every request. Set BISHOP_MONITOR_ALLOW_ANY_LOCAL_USER=1 to allow every local user.');
    });
  }
});
