import http from 'node:http';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  readConfig, readRuns, readWatcher, readProcesses, readLog, readLedger, circuitOpen, readGithub,
} from './sources.mjs';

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

const allowedHosts = new Set([`127.0.0.1:${PORT}`, `localhost:${PORT}`]);

function sendJson(res, status, body) {
  res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
  res.end(JSON.stringify(body));
}

async function api(pathname, res) {
  if (pathname === '/api/local') {
    const config = await readConfig();
    const [watcher, open, costToday, processes, runs] = await Promise.all([
      readWatcher(),
      circuitOpen(config.workdir),
      readLedger(config.workdir),
      readProcesses(),
      readRuns(config.workdir),
    ]);
    return sendJson(res, 200, {
      generatedAt: new Date().toISOString(),
      watcher,
      circuitOpen: open,
      costToday,
      processes,
      runs,
    });
  }
  if (pathname === '/api/github') {
    return sendJson(res, 200, await readGithub(await readConfig()));
  }
  if (pathname === '/api/log') {
    return sendJson(res, 200, { lines: await readLog() });
  }
  return sendJson(res, 404, { error: 'not found' });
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
  if (req.method !== 'GET') {
    res.writeHead(405, { allow: 'GET' }).end();
    return;
  }
  const { pathname } = new URL(req.url ?? '/', `http://${HOST}:${PORT}`);
  try {
    if (pathname === '/api' || pathname.startsWith('/api/')) await api(pathname, res);
    else await serveStatic(pathname, res);
  } catch (err) {
    sendJson(res, 500, { error: String(err.message ?? err) });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`bishop-monitor listening on http://${HOST}:${PORT}`);
});
