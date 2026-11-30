import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseGraphText } from './graph.mjs';

const TEXT = `triage --ok--> workspace
workspace --ok--> context
context --ok--> spec
spec --ok--> spec_lint
spec_lint --errors--> spec
spec_lint --ok--> spec_gate
spec_gate --ok--> tests_first
spec_gate --waiting--> END
spec_gate --revise--> spec
tests_first --ok--> red_check
tests_first --skip--> converge
red_check --not_red--> tests_first
red_check --ok--> converge
converge --ok--> review
review --findings--> converge
review --ok--> security_review
security_review --findings--> converge
security_review --ok--> pr
pr --ok--> ci
ci --failed--> ci_fix
ci_fix --ok--> ci
ci --ok--> finish
finish --ok--> END
`;

test('parseGraphText returns nodes in order', () => {
  assert.deepEqual(parseGraphText(TEXT).nodes, [
    'triage', 'workspace', 'context', 'spec', 'spec_lint', 'spec_gate', 'tests_first',
    'red_check', 'converge', 'review', 'security_review', 'pr', 'ci', 'ci_fix', 'finish',
  ]);
});

test('parseGraphText returns the loop edges', () => {
  assert.deepEqual(parseGraphText(TEXT).loops, [
    { from: 'spec_lint', to: 'spec', label: 'errors' },
    { from: 'spec_gate', to: 'spec', label: 'revise' },
    { from: 'red_check', to: 'tests_first', label: 'not_red' },
    { from: 'review', to: 'converge', label: 'findings' },
    { from: 'security_review', to: 'converge', label: 'findings' },
  ]);
});

test('parseGraphText skips unknown lines', () => {
  assert.deepEqual(parseGraphText('hello\n\n'), { nodes: [], loops: [] });
});
