import { test } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { hexToIPv4, socketUid, peerGuard, tableReadable, TCP_TABLE } from './peer.mjs';

const TABLE = `  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:10D6 0100007F:C350 01 00000000:00000000 00:00000000 00000000  1000        0 1 1
   1: 0100007F:C350 0100007F:10D6 01 00000000:00000000 00:00000000 00000000  1001        0 2 1
`;
const client = { address: '127.0.0.1', port: 50000 };
const server = { address: '127.0.0.1', port: 4310 };
const fakeSocket = () => ({ remoteAddress: '127.0.0.1', remotePort: 50000, localAddress: '127.0.0.1', localPort: 4310 });

test('hexToIPv4 handles both byte orders', () => {
  assert.equal(hexToIPv4('0100007F', true), '127.0.0.1');
  assert.equal(hexToIPv4('7F000001', false), '127.0.0.1');
});

test('socketUid finds the owner of a socket', () => {
  assert.equal(socketUid(TABLE, client, server, true), 1001);
  assert.equal(socketUid(TABLE, server, client, true), 1000);
  assert.equal(socketUid(TABLE, { address: '127.0.0.1', port: 50001 }, server, true), null);
  assert.equal(socketUid(TABLE, { address: '::ffff:127.0.0.1', port: 50000 }, server, true), 1001);
});

test('peerGuard compares the owner uid', async () => {
  const read = async () => TABLE;
  assert.equal(await peerGuard({ ownerUid: 1001, read })(fakeSocket()), true);
  assert.equal(await peerGuard({ ownerUid: 1000, read })(fakeSocket()), false);
});

test('peerGuard caches the result per socket', async () => {
  let calls = 0;
  const guard = peerGuard({ ownerUid: 1001, read: async () => { calls += 1; return TABLE; } });
  const socket = fakeSocket();
  assert.equal(await guard(socket), true);
  assert.equal(await guard(socket), true);
  assert.equal(calls, 1);
});

test('peerGuard fails closed when the table cannot be read', async () => {
  const read = async () => { throw new Error('no table'); };
  assert.equal(await peerGuard({ ownerUid: 1001, read })(fakeSocket()), false);
});

test('peerGuard with allowAny does not read the table', async () => {
  let calls = 0;
  const read = async () => { calls += 1; return TABLE; };
  assert.equal(await peerGuard({ ownerUid: 1, allowAny: true, read })(fakeSocket()), true);
  assert.equal(calls, 0);
});

async function statusFor(ownerUid) {
  const guard = peerGuard({ ownerUid });
  const srv = http.createServer(async (req, res) => {
    const ok = await guard(req.socket);
    res.writeHead(ok ? 200 : 403).end(ok ? 'ok' : 'forbidden');
  });
  await new Promise((resolve) => srv.listen(0, '127.0.0.1', resolve));
  try {
    const res = await fetch(`http://127.0.0.1:${srv.address().port}/`, { headers: { connection: 'close' } });
    return res.status;
  } finally {
    srv.closeAllConnections();
    await new Promise((resolve) => srv.close(resolve));
  }
}

test('peerGuard reads the real kernel table', async (t) => {
  if (!(await tableReadable())) {
    t.skip(`${TCP_TABLE} is not readable`);
    return;
  }
  assert.equal(await statusFor(process.getuid()), 200);
  assert.equal(await statusFor(process.getuid() + 1), 403);
});
