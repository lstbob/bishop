import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, appendFile, utimes } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { readConfig, readLedger } from './sources.mjs';

const tmp = () => mkdtemp(path.join(tmpdir(), 'bishop-sources-'));

test('readConfig returns defaults and an error for a missing file', async () => {
  const cfg = await readConfig('/nonexistent/x.toml');
  assert.match(cfg.configError, /missing/);
  assert.deepEqual(cfg.repos, []);
  assert.equal(cfg.triggerLabel, 'bishop');
});

test('readConfig caches until the file changes', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'config.toml');
  await writeFile(file, '[notify]\ngithub_repo = "o/one"\n');
  const a = await readConfig(file);
  const b = await readConfig(file);
  assert.equal(a, b);
  assert.equal(a.configError, null);
  assert.deepEqual(a.repos, ['o/one']);
  await writeFile(file, '[notify]\ngithub_repo = "o/two"\n');
  const later = new Date(Date.now() + 5000);
  await utimes(file, later, later);
  const c = await readConfig(file);
  assert.notEqual(c, a);
  assert.deepEqual(c.repos, ['o/two']);
});

test('readConfig caches a config with includes until an include changes', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'config.toml');
  const inc = path.join(dir, 'project.toml');
  await writeFile(inc, '[[project]]\nowner = "o"\nrepos = ["a"]\n');
  await writeFile(file, `include = [${JSON.stringify(inc)}]\n`);
  const a = await readConfig(file);
  const savedPath = process.env.PATH;
  process.env.PATH = '/nonexistent';
  let b;
  try {
    b = await readConfig(file);
  } finally {
    process.env.PATH = savedPath;
  }
  assert.equal(a, b);
  assert.deepEqual(a.repos, ['o/a']);
  await writeFile(inc, '[[project]]\nowner = "o"\nrepos = ["b"]\n');
  const later = new Date(Date.now() + 5000);
  await utimes(inc, later, later);
  const c = await readConfig(file);
  assert.notEqual(c, a);
  assert.deepEqual(c.repos, ['o/b']);
});

test('readConfig reports a missing include and keeps the other projects', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'config.toml');
  const inc = path.join(dir, 'project.toml');
  const gone = path.join(dir, 'gone.toml');
  await writeFile(inc, '[[project]]\nowner = "o"\nrepos = ["a"]\n');
  await writeFile(file, `include = [${JSON.stringify(gone)}, ${JSON.stringify(inc)}]\n`);
  const cfg = await readConfig(file);
  assert.equal(cfg.configError, `the include file ${gone} is missing`);
  assert.deepEqual(cfg.repos, ['o/a']);
  await writeFile(gone, '[[project]]\nowner = "o"\nrepos = ["b"]\n');
  const fixed = await readConfig(file);
  assert.equal(fixed.configError, null);
  assert.deepEqual(fixed.repos, ['o/b', 'o/a']);
});

test('readConfig reports an include that is not valid TOML', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'config.toml');
  await writeFile(path.join(dir, 'bad.toml'), 'not = [valid');
  await writeFile(file, 'include = ["bad.toml"]\n');
  assert.match((await readConfig(file)).configError, /bad\.toml is not valid TOML/);
});

test('readConfig resolves a relative include from the folder of the config', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'config.toml');
  await writeFile(path.join(dir, 'project.toml'), '[[project]]\nowner = "o"\nrepos = ["a"]\n');
  await writeFile(file, 'include = ["project.toml"]\n');
  const cfg = await readConfig(file);
  assert.equal(cfg.configError, null);
  assert.deepEqual(cfg.repos, ['o/a']);
});

test('readConfig takes the watcher repository from notify.github_repo', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'config.toml');
  await writeFile(file, '[notify]\ngithub_repo = "o/config"\n[improve]\nharness_repo = "o/tool"\n');
  assert.equal((await readConfig(file)).cloudRepo, 'o/config');
  await writeFile(file, '[improve]\nharness_repo = "o/tool"\n');
  const later = new Date(Date.now() + 5000);
  await utimes(file, later, later);
  assert.equal((await readConfig(file)).cloudRepo, 'o/tool');
});

test('readConfig reports invalid TOML', async () => {
  const dir = await tmp();
  const file = path.join(dir, 'bad.toml');
  await writeFile(file, 'not = [valid');
  const cfg = await readConfig(file);
  assert.match(cfg.configError, /not valid TOML/);
});

test('readLedger sums today and caches until the file changes', async () => {
  const dir = await tmp();
  const now = new Date();
  const pad = (n) => String(n).padStart(2, '0');
  const today = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  const row = (at, cost) => `${JSON.stringify({ at: `${at}T10:00:00`, cost_usd: cost })}\n`;
  await writeFile(path.join(dir, 'ledger.jsonl'), row(today, 1.5) + row(today, 2) + row('2000-01-01', 9));
  assert.equal(await readLedger(dir), 3.5);
  assert.equal(await readLedger(dir), 3.5);
  await appendFile(path.join(dir, 'ledger.jsonl'), row(today, 0.5));
  assert.equal(await readLedger(dir), 4);
});
