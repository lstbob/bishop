import { Component, input } from '@angular/core';
import { NodeStatus, RunView, StageGraph } from './models';

const LABELS: Record<NodeStatus | 'none', string> = {
  passed: 'passed',
  running: 'running now',
  slow: 'running longer than expected',
  failed: 'stopped here',
  waiting: 'waiting',
  none: 'not reached',
};

@Component({
  selector: 'app-run-graph',
  template: `
    @if (graph().nodes.length) {
      <ol class="pipeline" [attr.aria-label]="'Stages of ' + run().ref">
        @for (n of graph().nodes; track n; let last = $last) {
          <li class="node s-{{ status(n) }}" [title]="n + ': ' + label(n)">
            {{ n }}@if (visits(n) > 1) { ×{{ visits(n) }}}
            @if (timed(n)) {
              <br /><small>{{ elapsed(n) }}</small>
            }
          </li>
          @if (!last) {
            <li class="arrow" aria-hidden="true">→</li>
          }
        }
      </ol>
      @if (graph().loops.length) {
        <p class="loops">Loops:
          @for (l of graph().loops; track $index; let last = $last) {
            <code>{{ l.from }} → {{ l.to }}</code> ({{ l.label }}){{ last ? '' : ', ' }}
          }
        </p>
      }
      <p class="legend">
        <span class="node s-passed">passed</span>
        <span class="node s-running">running</span>
        <span class="node s-slow">slow</span>
        <span class="node s-failed">failed</span>
        <span class="node s-none">not reached</span>
      </p>
      @if (run().prs.length || run().ciUrl) {
        <p class="links">Links:
          @for (p of run().prs; track p.repo) {
            <a [href]="p.url" target="_blank" rel="noopener">{{ p.repo }}#{{ p.number }}</a>{{ ' ' }}
          }
          @if (run().ciUrl) { <a [href]="run().ciUrl" target="_blank" rel="noopener">last CI run ↗</a> }
        </p>
      }
      @if (run().heldFiles.length) {
        <p class="held">Waits for a person to merge. Files on the review list:
          @for (file of run().heldFiles; track file; let last = $last) {
            <code>{{ file }}</code>{{ last ? '' : ', ' }}
          }
        </p>
      }
      @if (run().stopText) {
        <details class="stop" open><summary>Full note</summary><div class="stop-text">{{ run().stopText }}</div></details>
      }
    } @else {
      <p class="muted">The stage graph is not available.</p>
    }
  `,
  styles: `
    .pipeline { display: flex; flex-wrap: wrap; gap: 0.25rem; list-style: none; padding: 0; align-items: center; }
    .node { padding: 0.25rem 0.5rem; border-radius: 4px; border: 1px solid; font-size: 0.85rem; }
    .s-passed { background: #2e7d32; color: #fff; border-color: #2e7d32; }
    .s-running { background: #1565c0; color: #fff; border-color: #1565c0; }
    .s-slow { background: #f9a825; color: #000; border-color: #f9a825; }
    .s-failed { background: #c62828; color: #fff; border-color: #c62828; }
    .s-waiting { background: transparent; border: 1px dashed #888; }
    .s-none { background: transparent; color: #888; border-color: #ccc; }
    .arrow { color: #888; }
    .stop-text { white-space: pre-wrap; max-width: 80rem; font-size: 0.85rem; line-height: 1.4; }
    .loops, .legend, .links, .held { margin: 0.4rem 0; font-size: 0.85rem; }
    .legend .node { display: inline-block; margin-right: 0.4rem; padding: 0 0.4rem; font-size: 0.75rem; }
  `,
})
export class RunGraph {
  readonly run = input.required<RunView>();
  readonly graph = input.required<StageGraph>();

  status(n: string): NodeStatus | 'none' {
    return this.run().nodes?.[n]?.status ?? 'none';
  }

  label(n: string): string {
    return LABELS[this.status(n)];
  }

  visits(n: string): number {
    return this.run().nodes?.[n]?.visits ?? 0;
  }

  timed(n: string): boolean {
    const s = this.status(n);
    return s === 'running' || s === 'slow';
  }

  elapsed(n: string): string {
    const minutes = Math.floor((this.run().nodes[n].seconds ?? 0) / 60);
    return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${minutes % 60}m` : `${minutes}m`;
  }
}
