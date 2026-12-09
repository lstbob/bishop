import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mapRun, groupOf, sortRuns, nodeStates, shortReason } from './mapRun.mjs';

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

test('a run that waits for a merge is in the group Ready to merge', () => {
  assert.equal(groupOf('done', true), 'Ready to merge');
  assert.equal(groupOf('done', false), 'Done');
  assert.equal(mapRun({ ...sample, stage: 'done', awaiting_merge: true }).group, 'Ready to merge');
  assert.equal(mapRun({ ...sample, stage: 'done', awaiting_merge: false }).group, 'Done');
  assert.equal(mapRun({ ...sample, stage: 'done' }).group, 'Done');
});

test('mapRun maps heldFiles', () => {
  const held = ['tsqr/.github/workflows/ci.yml'];
  assert.deepEqual(mapRun({ ...sample, held_files: held }).heldFiles, held);
  assert.deepEqual(mapRun(sample).heldFiles, []);
});

test('sortRuns puts Ready to merge after Needs human and before Failed', () => {
  const failed = mapRun({ ...sample, number: 1, stage: 'failed' });
  const ready = mapRun({ ...sample, number: 2, stage: 'done', awaiting_merge: true });
  const human = mapRun({ ...sample, number: 3, stage: 'needs_human' });
  assert.deepEqual(sortRuns([failed, ready, human]).map((r) => r.number), [3, 2, 1]);
});

test('sortRuns orders by group then updatedAt desc', () => {
  const a = mapRun({ ...sample, number: 1, stage: 'done' });
  const b = mapRun({ ...sample, number: 2, stage: 'triaged', history: [{ at: '2026-01-01' }] });
  const c = mapRun({ ...sample, number: 3, stage: 'triaged', history: [{ at: '2026-02-01' }] });
  assert.deepEqual(sortRuns([a, b, c]).map((r) => r.number), [3, 2, 1]);
});

const NOW = new Date('2026-11-01T14:00:00Z');

test('nodeStates marks passed nodes and counts visits', () => {
  const st = {
    started_at: '2026-11-01T10:00:00Z',
    stage: 'done',
    history: [
      { at: '2026-11-01T10:10:00Z', node: 'triage' },
      { at: '2026-11-01T10:20:00Z', node: 'converge' },
      { at: '2026-11-01T10:30:00Z', stage: 'x' },
      { at: '2026-11-01T10:40:00Z', node: 'converge' },
    ],
  };
  const n = nodeStates(st, NOW);
  assert.equal(n.triage.status, 'passed');
  assert.equal(n.triage.visits, 1);
  assert.equal(n.triage.seconds, 600);
  assert.equal(n.converge.visits, 2);
  assert.equal(n.converge.seconds, 1200);
  assert.equal(n.review, undefined);
});

test('nodeStates marks a Working node running or slow', () => {
  const base = { started_at: '2026-11-01T10:00:00Z', stage: 'converging', node: 'converge' };
  const run = nodeStates({ ...base, history: [{ at: '2026-11-01T13:55:00Z', node: 'spec' }] }, NOW);
  assert.equal(run.converge.status, 'running');
  assert.equal(run.converge.seconds, 300);
  const slow = nodeStates({ ...base, history: [{ at: '2026-11-01T12:00:00Z', node: 'spec' }] }, NOW);
  assert.equal(slow.converge.status, 'slow');
});

test('nodeStates marks the current node failed when a human is needed', () => {
  const n = nodeStates({ started_at: '2026-11-01T10:00:00Z', stage: 'needs_human', node: 'review', history: [] }, NOW);
  assert.equal(n.review.status, 'failed');
});

test('nodeStates marks the current node waiting', () => {
  const n = nodeStates({ started_at: '2026-11-01T10:00:00Z', stage: 'waiting', node: 'spec_gate', history: [] }, NOW);
  assert.equal(n.spec_gate.status, 'waiting');
});

test('nodeStates ignores node END', () => {
  const n = nodeStates({ started_at: '2026-11-01T10:00:00Z', stage: 'done', node: 'END', history: [] }, NOW);
  assert.deepEqual(n, {});
});

const SENTENCE_INPUT =
  'The agent finished the first part of the work. ' +
  'It then found that the second part needs a decision from a person because the two services disagree about the contract. ' +
  'More detail follows here.';
const NO_END_INPUT =
  'the agent found that the second part needs a decision from a person because the two services disagree about the contract and it cannot choose a side without more input from the owner';

test('shortReason keeps a short text', () => {
  assert.equal(shortReason('one  short\n text'), 'one short text');
});

test('shortReason cuts a long text at a sentence end', () => {
  assert.equal(shortReason(SENTENCE_INPUT), 'The agent finished the first part of the work.');
});

test('shortReason cuts a long text without a sentence end at a space', () => {
  assert.equal(
    shortReason(NO_END_INPUT),
    'the agent found that the second part needs a decision from a person because the two services disagree about the contract and it cannot choose a side without…',
  );
});

test('mapRun maps prs, ciUrl and stopText', () => {
  const v = mapRun({ ...sample, prs: { tsqr: 12, e2e: 3 }, ci_url: 'https://ci/1', stop_text: 'full text' });
  assert.deepEqual(v.prs, [
    { repo: 'tsqr', number: 12, url: 'https://github.com/lstbob/tsqr/pull/12' },
    { repo: 'e2e', number: 3, url: 'https://github.com/lstbob/e2e/pull/3' },
  ]);
  assert.equal(v.ciUrl, 'https://ci/1');
  assert.equal(v.stopText, 'full text');
});

test('mapRun defaults prs, ciUrl and stopText', () => {
  const v = mapRun(sample);
  assert.deepEqual(v.prs, []);
  assert.equal(v.ciUrl, null);
  assert.equal(v.stopText, null);
});

test('mapRun uses a long old note as stopText', () => {
  const long = SENTENCE_INPUT;
  const v = mapRun({ ...sample, history: [{ at: '2026-11-01T10:00:00Z', node: 'plan', note: long }] });
  assert.equal(v.stopText, long);
  assert.equal(v.lastNote, 'The agent finished the first part of the work.');
});

test('mapRun maps startedAt', () => {
  assert.equal(mapRun(sample).startedAt, '2026-11-01T10:00:00Z');
  assert.equal(mapRun({ ...sample, started_at: undefined }).startedAt, null);
});

test('sortRuns orders by the real time, not by the text of the time', () => {
  const runs = [
    { ref: 'older', group: 'Done', updatedAt: '2026-12-08T22:00:00+02:00' },
    { ref: 'newer', group: 'Done', updatedAt: '2026-12-08T21:00:00+00:00' },
  ];
  assert.deepEqual(sortRuns(runs).map((r) => r.ref), ['newer', 'older']);
});

test('mapRun sets finishedAt to the time the run reached a done stage', () => {
  const done = {
    ...sample,
    stage: 'done',
    history: [...sample.history, { at: '2026-11-01T13:00:00Z', stage: 'done', note: 'after ci' }, { at: '2026-11-01T13:05:00Z', label: 'x' }],
  };
  assert.equal(mapRun(done).finishedAt, '2026-11-01T13:00:00Z');
  assert.equal(mapRun(sample).finishedAt, null);
});
