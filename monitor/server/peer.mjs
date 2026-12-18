import { readFile } from 'node:fs/promises';
import os from 'node:os';

export const TCP_TABLE = '/proc/net/tcp';

export function hexToIPv4(hex, littleEndian = os.endianness() === 'LE') {
  const bytes = [0, 2, 4, 6].map((i) => parseInt(hex.slice(i, i + 2), 16));
  return (littleEndian ? bytes.reverse() : bytes).join('.');
}

function endpoint(text, littleEndian) {
  const [ip, port] = text.split(':');
  return { address: hexToIPv4(ip, littleEndian), port: parseInt(port, 16) };
}

const plain = (address) => String(address ?? '').replace(/^::ffff:/, '');

export function socketUid(table, local, remote, littleEndian = os.endianness() === 'LE') {
  for (const line of table.split('\n').slice(1)) {
    const cols = line.trim().split(/\s+/);
    if (cols.length < 8) continue;
    const l = endpoint(cols[1], littleEndian);
    const r = endpoint(cols[2], littleEndian);
    if (
      l.address === plain(local.address) && l.port === local.port &&
      r.address === plain(remote.address) && r.port === remote.port
    ) {
      return Number(cols[7]);
    }
  }
  return null;
}

export async function tableReadable(read = (f) => readFile(f, 'utf8')) {
  try {
    await read(TCP_TABLE);
    return true;
  } catch {
    return false;
  }
}

export function peerGuard({ ownerUid, allowAny = false, read = (f) => readFile(f, 'utf8') }) {
  const seen = new WeakMap();
  return async (socket) => {
    if (allowAny) return true;
    if (seen.has(socket)) return seen.get(socket);
    let ok = false;
    try {
      const uid = socketUid(
        await read(TCP_TABLE),
        { address: socket.remoteAddress, port: socket.remotePort },
        { address: socket.localAddress, port: socket.localPort },
      );
      ok = uid !== null && uid === ownerUid;
    } catch {
      ok = false;
    }
    seen.set(socket, ok);
    return ok;
  };
}
