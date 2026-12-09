import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  cloudItems, cloudWatcher, cloudWins, hideStaleLocal, mergeRuns, parseCloudLog, parseStateComment, pickState,
  visibleCloudItems,
} from './cloud.mjs';

const run = (id, status, conclusion = null) => ({
  id, status, conclusion, event: 'schedule', created_at: '2026-12-01T21:00:00Z',
  updated_at: '2026-12-01T21:10:00Z', html_url: `https://github.com/o/r/actions/runs/${id}`,
});

test('cloudWatcher reports an active run', () => {
  const w = cloudWatcher([run(3, 'in_progress'), run(2, 'completed', 'success')]);
  assert.equal(w.state, 'active');
  assert.equal(w.run.id, 3);
  assert.equal(w.last.id, 2);
});

test('cloudWatcher reports a queued run', () => {
  const w = cloudWatcher([run(4, 'queued')]);
  assert.equal(w.state, 'queued');
  assert.equal(w.last, null);
});

test('cloudWatcher reports stopped with the last conclusion', () => {
  const w = cloudWatcher([run(5, 'completed', 'failure'), run(4, 'completed', 'success')]);
  assert.equal(w.state, 'stopped');
  assert.equal(w.run, null);
  assert.equal(w.last.conclusion, 'failure');
});

test('cloudWatcher handles no runs', () => {
  assert.deepEqual(cloudWatcher([]), { state: 'stopped', run: null, last: null });
});

const LOG = [
  '\uFEFF2026-12-01T21:15:30.0000000Z ##[group]Run python3 -m bishop watch',
  '2026-12-01T21:15:31.0000000Z BISHOP_DIR: /home/runner/work',
  '2026-12-01T21:15:36.1234567Z 21:15:36 [tsqr-identity#18] specifying',
  '2026-12-01T21:15:37.1234567Z 21:15:37 [tsqr-identity#18] coding',
].join('\n');

test('parseCloudLog keeps only bishop lines', () => {
  assert.deepEqual(parseCloudLog(LOG), [
    '21:15:36 [tsqr-identity#18] specifying',
    '21:15:37 [tsqr-identity#18] coding',
  ]);
});

test('parseCloudLog keeps the last lines up to the limit', () => {
  assert.deepEqual(parseCloudLog(LOG, 1), ['21:15:37 [tsqr-identity#18] coding']);
});

const issue = (number, labels) => ({
  number, title: `t${number}`, labels, url: `https://github.com/o/r/issues/${number}`,
  updatedAt: `2026-12-01T10:0${number % 10}:00Z`,
});

const repos = (issues, prs = []) => [{ repo: 'o/r', issues, prs }];

test('cloudItems maps the label to a state and attaches the PR', () => {
  const prs = [{ number: 40, url: 'u40', headRefName: 'bugfix/18-x', checks: 'pending' }];
  const items = cloudItems(repos([issue(18, ['bishop', 'bishop:in-progress'])], prs), 'bishop');
  assert.equal(items.length, 1);
  assert.equal(items[0].state, 'Working');
  assert.deepEqual(items[0].pr, { number: 40, url: 'u40', checks: 'pending' });
  assert.equal(items[0].ref, 'o/r#18');
});

test('cloudItems skips issues for the local watcher', () => {
  const items = cloudItems(repos([issue(1, ['bishop:in-progress', 'bishop:local'])]), 'bishop');
  assert.deepEqual(items, []);
});

test('visibleCloudItems hides an issue with a newer open local run and keeps one with a Done run', () => {
  const items = [
    { ref: 'o/r#2', run: { updatedAt: '2026-12-01T10:00:00Z' } },
    { ref: 'o/r#3', run: { updatedAt: '2026-12-01T10:00:00Z' } },
  ];
  const local = [
    { ref: 'o/r#2', group: 'Working', updatedAt: '2026-12-01T11:00:00Z' },
    { ref: 'o/r#3', group: 'Done', updatedAt: '2026-12-01T11:00:00Z' },
  ];
  assert.deepEqual(visibleCloudItems(items, local).map((i) => i.ref), ['o/r#3']);
});

test('visibleCloudItems shows the cloud state when the open local run is older', () => {
  const items = [{ ref: 'o/r#67', run: { updatedAt: '2026-12-07T22:24:37Z' } }];
  const local = [{ ref: 'o/r#67', group: 'Waiting', updatedAt: '2026-12-04T18:16:04Z' }];
  assert.deepEqual(visibleCloudItems(items, local).map((i) => i.ref), ['o/r#67']);
});

test('visibleCloudItems hides an issue without a published run when a local run is open', () => {
  const items = [{ ref: 'o/r#5', run: null }];
  const local = [{ ref: 'o/r#5', group: 'Waiting', updatedAt: '2026-12-01T11:00:00Z' }];
  assert.deepEqual(visibleCloudItems(items, local), []);
});

test('hideStaleLocal drops an open local run only when the cloud state is newer', () => {
  const items = [
    { ref: 'o/r#67', run: { updatedAt: '2026-12-07T22:24:37Z' } },
    { ref: 'o/r#8', run: { updatedAt: '2026-12-01T10:00:00Z' } },
  ];
  const local = [
    { ref: 'o/r#67', group: 'Waiting', updatedAt: '2026-12-04T18:16:04Z' },
    { ref: 'o/r#8', group: 'Working', updatedAt: '2026-12-01T11:00:00Z' },
    { ref: 'o/r#9', group: 'Waiting', updatedAt: '2026-12-01T11:00:00Z' },
  ];
  assert.deepEqual(hideStaleLocal(local, items).map((r) => r.ref), ['o/r#8', 'o/r#9']);
});

test('cloudWins is false at the same time and without a run', () => {
  const local = { updatedAt: '2026-12-01T10:00:00Z' };
  assert.equal(cloudWins({ run: { updatedAt: '2026-12-01T12:00:00+02:00' } }, local), false);
  assert.equal(cloudWins({ run: null }, local), false);
});

test('cloudItems queues an issue with only the trigger label and skips merged ones', () => {
  const issues = [issue(4, ['bishop']), issue(5, ['bishop:merged'])];
  const items = cloudItems(repos(issues), 'bishop');
  assert.deepEqual(items.map((i) => [i.ref, i.state]), [['o/r#4', 'Queued']]);
});

const stateBody = (json) => `**bishop status:** step \`spec\`\n\n<!-- bishop:state ${json} -->`;

test('parseStateComment returns the state object', () => {
  const s = parseStateComment(stateBody('{"owner":"o","repo":"r","number":1,"node":"spec"}'));
  assert.deepEqual(s, { owner: 'o', repo: 'r', number: 1, node: 'spec' });
});

test('parseStateComment returns null for a body without a marker', () => {
  assert.equal(parseStateComment('hello'), null);
  assert.equal(parseStateComment(null), null);
});

test('parseStateComment returns null for broken JSON', () => {
  assert.equal(parseStateComment(stateBody('{"owner":')), null);
});

test('parseStateComment returns null for a JSON array', () => {
  assert.equal(parseStateComment(stateBody('[1,2]')), null);
});

test('parseStateComment reads a note with an escaped arrow', () => {
  const s = parseStateComment(stateBody('{"history":[{"note":"a --\\u003e b"}]}'));
  assert.equal(s.history[0].note, 'a --> b');
});

test('cloudItems items have no run yet', () => {
  const issues = [{ number: 9, title: 't', labels: ['bishop'], url: 'u', updatedAt: '2026-12-01T00:00:00Z' }];
  const items = cloudItems([{ repo: 'o/r', issues, prs: [] }], 'bishop');
  assert.equal(items.length, 1);
  assert.equal(items[0].run, null);
});

const comment = (assoc, node) => ({
  author_association: assoc,
  body: stateBody(`{"owner":"o","repo":"r","number":1,"node":"${node}"}`),
});

test('pickState prefers the owner comment over a later untrusted one', () => {
  const s = pickState([comment('OWNER', 'spec'), comment('NONE', 'evil')]);
  assert.equal(s.node, 'spec');
});

test('pickState returns null when only an untrusted comment has the marker', () => {
  assert.equal(pickState([comment('NONE', 'evil')]), null);
});

test('pickState accepts a collaborator comment', () => {
  assert.equal(pickState([comment('COLLABORATOR', 'build')]).node, 'build');
});

test('pickState returns null for no comments', () => {
  assert.equal(pickState([]), null);
});

const view = (ref, group, updatedAt, source) => ({ ref, group, updatedAt, source });

test('mergeRuns adds a cloud run that has no local record', () => {
  const merged = mergeRuns([view('o/a#1', 'Done', '2026-12-01T10:00:00Z', 'local')], [view('o/b#2', 'Done', '2026-12-08T22:47:00Z', 'cloud')]);
  assert.deepEqual(merged.map((r) => r.ref), ['o/b#2', 'o/a#1']);
});

test('mergeRuns replaces an older local record with the newer cloud run', () => {
  const merged = mergeRuns([view('o/a#33', 'Waiting', '2026-12-04T18:15:43Z', 'local')], [view('o/a#33', 'Done', '2026-12-08T23:07:00Z', 'cloud')]);
  assert.equal(merged.length, 1);
  assert.equal(merged[0].source, 'cloud');
  assert.equal(merged[0].group, 'Done');
});

test('mergeRuns keeps the local record when it is newer or at the same time', () => {
  const local = [view('o/a#5', 'Working', '2026-12-09T10:00:00Z', 'local'), view('o/a#6', 'Done', '2026-12-08T10:00:00Z', 'local')];
  const cloud = [view('o/a#5', 'Done', '2026-12-08T10:00:00Z', 'cloud'), view('o/a#6', 'Done', '2026-12-08T10:00:00Z', 'cloud')];
  assert.deepEqual(mergeRuns(local, cloud).map((r) => r.source), ['local', 'local']);
});
