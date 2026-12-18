const REF_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+#\d+$/;

export function isValidRef(ref) {
  if (typeof ref !== 'string' || !REF_RE.test(ref)) return false;
  return !ref.split('#')[0].split('/').some((part) => part === '.' || part === '..');
}

export function checkPost(headers, port) {
  if (headers['x-bishop-monitor'] !== '1') return 'missing X-Bishop-Monitor header';
  const type = String(headers['content-type'] ?? '').split(';')[0].trim().toLowerCase();
  if (type !== 'application/json') return 'Content-Type must be application/json';
  const origin = headers.origin;
  if (origin === undefined) return null;
  if (origin === `http://127.0.0.1:${port}` || origin === `http://localhost:${port}`) return null;
  return 'origin not allowed';
}
