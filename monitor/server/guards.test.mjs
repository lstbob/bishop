import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isValidRef, checkPost } from './guards.mjs';

const json = { 'x-bishop-monitor': '1', 'content-type': 'application/json' };

test('isValidRef accepts valid refs', () => {
  for (const ref of ['lstbob/tsqr#7', 'a/b#1', 'My_Org.x/repo-1.2#123']) {
    assert.equal(isValidRef(ref), true, ref);
  }
});

test('isValidRef rejects invalid refs', () => {
  for (const ref of ['a/b#1; rm -rf', '../x#1', 'a/b#', 'a/b', 'a#1', '/b#1', 'a/b#1\n', 'a b/c#1', '', null, 5, undefined]) {
    assert.equal(isValidRef(ref), false, String(ref));
  }
});

test('checkPost rejects a missing header', () => {
  assert.equal(typeof checkPost({}, 4310), 'string');
  assert.equal(typeof checkPost({ 'x-bishop-monitor': '0' }, 4310), 'string');
});

test('checkPost rejects a wrong origin', () => {
  const h = { ...json, origin: 'http://evil.com' };
  assert.equal(typeof checkPost(h, 4310), 'string');
  assert.equal(typeof checkPost({ ...h, origin: 'http://127.0.0.1:9999' }, 4310), 'string');
});

test('checkPost accepts a correct origin', () => {
  assert.equal(checkPost({ ...json, origin: 'http://127.0.0.1:4310' }, 4310), null);
  assert.equal(checkPost({ ...json, origin: 'http://localhost:4310' }, 4310), null);
});

test('checkPost accepts no origin', () => {
  assert.equal(checkPost(json, 4310), null);
});

test('checkPost rejects a missing or wrong content type', () => {
  assert.equal(typeof checkPost({ 'x-bishop-monitor': '1' }, 4310), 'string');
  assert.equal(typeof checkPost({ 'x-bishop-monitor': '1', 'content-type': 'text/plain' }, 4310), 'string');
});

test('checkPost accepts JSON with a charset or other case', () => {
  const h = { 'x-bishop-monitor': '1' };
  assert.equal(checkPost({ ...h, 'content-type': 'application/json; charset=utf-8' }, 4310), null);
  assert.equal(checkPost({ ...h, 'content-type': 'Application/JSON' }, 4310), null);
});
