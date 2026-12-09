import { Component, computed, inject, input, signal } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { LocalService } from './data.service';
import { RunView, StageGraph } from './models';
import { RunGraph } from './run-graph';

const STOPPABLE = new Set(['Working', 'Waiting']);
const RESUMABLE = new Set(['Needs human', 'Failed']);
const GROUPS = ['Working', 'Needs human', 'Ready to merge', 'Failed', 'Waiting', 'Done'];

@Component({
  selector: 'app-runs-table',
  imports: [DatePipe, DecimalPipe, RunGraph],
  template: `
    @for (g of groups(); track g.name) {
      <h3>{{ g.name }} <span class="count">{{ g.runs.length }}</span></h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th></th><th>Ref</th><th>Stage</th><th>Node</th><th>PR</th><th>CI</th><th>Review / CI</th>
              <th>Cost</th><th>Last note</th><th>Started</th><th>Finished</th><th>Updated</th><th>Action</th>
            </tr>
          </thead>
          <tbody>
            @for (r of g.runs; track r.ref) {
              <tr>
                <td>
                  <button type="button" class="expand" [attr.aria-expanded]="isOpen(r.ref)" [attr.aria-label]="(isOpen(r.ref) ? 'Hide stages of ' : 'Show stages of ') + r.ref" (click)="toggle(r.ref)">{{ isOpen(r.ref) ? '▾' : '▸' }}</button>
                </td>
                <td>
                  <a [href]="r.issueUrl" target="_blank" rel="noopener">{{ r.ref }}</a>
                  @if (r.source === 'cloud') { <span class="chip">cloud</span> }
                </td>
                <td>{{ r.stage }}</td>
                <td>{{ r.node }}</td>
                <td>
                  @for (p of r.prs; track p.repo) {
                    <a [href]="p.url" target="_blank" rel="noopener">{{ p.repo === r.repo ? '#' + p.number : p.repo + '#' + p.number }}</a>{{ ' ' }}
                  } @empty {
                    @if (r.pr) { <a [href]="prUrl(r)" target="_blank" rel="noopener">#{{ r.pr }}</a> }
                  }
                </td>
                <td>@if (r.ciUrl) { <a [href]="r.ciUrl" target="_blank" rel="noopener">run ↗</a> }</td>
                <td>{{ r.reviewRound }} / {{ r.ciRound }}</td>
                <td>\${{ r.costUsd | number: '1.2-2' }}</td>
                <td class="note" [title]="r.stopText || r.lastNote || ''">{{ r.lastNote }}</td>
                <td>{{ r.startedAt | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ r.finishedAt | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ r.updatedAt | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>
                  @if (stoppable(r)) {
                    <button type="button" [disabled]="svc.busy()" [attr.aria-label]="'Stop ' + r.ref" (click)="stop(r)">Stop</button>
                  }
                  @if (resumable(r)) {
                    <button type="button" [disabled]="svc.busy()" [attr.aria-label]="'Resume ' + r.ref" (click)="resume(r)">Resume</button>
                  }
                </td>
              </tr>
              @if (isOpen(r.ref)) {
                <tr class="graph-row"><td colspan="13"><app-run-graph [run]="r" [graph]="graph()" /></td></tr>
              }
            }
          </tbody>
        </table>
      </div>
    }
    @if (groups().length === 0) {
      <p class="muted">No runs.</p>
    }
  `,
  styles: `
    .note { max-width: 36rem; overflow: hidden; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; }
  `,
})
export class RunsTable {
  protected readonly svc = inject(LocalService);
  readonly runs = input.required<RunView[]>();
  readonly graph = input.required<StageGraph>();
  readonly expanded = signal<Set<string>>(new Set());
  readonly groups = computed(() =>
    GROUPS.map((name) => ({ name, runs: this.runs().filter((r) => r.group === name) })).filter(
      (g) => g.runs.length > 0,
    ),
  );

  toggle(ref: string): void {
    const next = new Set(this.expanded());
    if (!next.delete(ref)) next.add(ref);
    this.expanded.set(next);
  }

  isOpen(ref: string): boolean {
    return this.expanded().has(ref);
  }

  prUrl(r: RunView): string {
    return `https://github.com/${r.owner}/${r.repo}/pull/${r.pr}`;
  }

  stoppable(r: RunView): boolean {
    return STOPPABLE.has(r.group);
  }

  resumable(r: RunView): boolean {
    return RESUMABLE.has(r.group);
  }

  stop(r: RunView): void {
    if (confirm(`Stop ${r.ref}? The run keeps its progress and can be retried.`)) this.svc.stopRun(r.ref);
  }

  resume(r: RunView): void {
    if (confirm(`Resume ${r.ref}? bishop continues it from the last step.`)) this.svc.resumeRun(r.ref);
  }
}
