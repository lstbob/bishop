import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mapRun, groupOf, sortRuns } from './mapRun.mjs';

const sample = {
  owner: 'lstbob',
  repo: 'tsqr',
  number: 7,
  stage: 'specified',
  node: 'plan',
  branch: 'feature/7-x',
  pr: 12,
  review_round: 1,
  ci_round: 2,
  cost_usd: 1.5,
  resume_after: null,
  started_at: '2026-11-01T10:00:00Z',
  history: [
    { at: '2026-11-01T10:00:00Z', node: 'triage', note: 'first' },
    { at: '2026-11-01T11:00:00Z', node: 'plan', note: 'second' },
    { at: '2026-11-01T12:00:00Z', label: 'tick' },
  ],
};

test('mapRun maps fields', () => {
  const v = mapRun(sample);
  assert.equal(v.ref, 'lstbob/tsqr#7');
  assert.equal(v.reviewRound, 1);
  assert.equal(v.ciRound, 2);
  assert.equal(v.costUsd, 1.5);
  assert.equal(v.pr, 12);
  assert.equal(v.issueUrl, 'https://github.com/lstbob/tsqr/issues/7');
});

test('mapRun takes lastNote and updatedAt from history', () => {
  const v = mapRun(sample);
  assert.equal(v.lastNote, 'second');
  assert.equal(v.updatedAt, '2026-11-01T12:00:00Z');
});

test('mapRun handles empty history', () => {
  const v = mapRun({ ...sample, history: [] });
  assert.equal(v.lastNote, null);
  assert.equal(v.updatedAt, sample.started_at);
});

test('group mapping', () => {
  assert.equal(mapRun({ ...sample, stage: 'needs_human' }).group, 'Needs human');
  assert.equal(mapRun({ ...sample, stage: 'waiting' }).group, 'Waiting');
  assert.equal(mapRun({ ...sample, stage: 'failed' }).group, 'Failed');
  assert.equal(mapRun({ ...sample, stage: 'strange' }).group, 'Working');
});

test('groupOf done stages', () => {
  for (const s of ['done', 'merged', 'released', 'closed']) assert.equal(groupOf(s), 'Done');
  assert.equal(groupOf('triaged'), 'Working');
});

test('sortRuns orders by group then updatedAt desc', () => {
  const a = mapRun({ ...sample, number: 1, stage: 'done' });
  const b = mapRun({ ...sample, number: 2, stage: 'triaged', history: [{ at: '2026-01-01' }] });
  const c = mapRun({ ...sample, number: 3, stage: 'triaged', history: [{ at: '2026-02-01' }] });
  assert.deepEqual(sortRuns([a, b, c]).map((r) => r.number), [3, 2, 1]);
});
