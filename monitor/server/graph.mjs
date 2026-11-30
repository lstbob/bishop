import { runBishop } from './sources.mjs';

const TTL_MS = 5 * 60_000;
const EDGE = /^(\S+) --(\S+)--> (\S+)$/;
let cache = null;

export function parseGraphText(text) {
  const edges = [];
  const nodes = [];
  for (const line of String(text).split('\n')) {
    const m = EDGE.exec(line.trim());
    if (!m) continue;
    const [, src, label, dst] = m;
    edges.push({ src, label, dst });
    if (src !== 'END' && !nodes.includes(src)) nodes.push(src);
  }
  const loops = edges
    .filter((e) => e.label !== 'ok' && e.dst !== 'END' && nodes.indexOf(e.dst) < nodes.indexOf(e.src))
    .map((e) => ({ from: e.src, to: e.dst, label: e.label }));
  return { nodes, loops };
}

export async function readGraph() {
  const now = Date.now();
  if (cache && cache.expires > now) return cache.value;
  const result = await runBishop(['graph', '--format', 'text']);
  if (!result.ok) return { nodes: [], loops: [] };
  const value = parseGraphText(result.output);
  if (!value.nodes.length) return value;
  cache = { value, expires: now + TTL_MS };
  return value;
}
