import { Component, computed, inject, input } from '@angular/core';
import { DecimalPipe } from '@angular/common';
import { LocalService } from './data.service';
import { RunView } from './models';

const STOPPABLE = new Set(['Working', 'Waiting']);
const RESUMABLE = new Set(['Needs human', 'Failed']);
const GROUPS = ['Working', 'Needs human', 'Failed', 'Waiting', 'Done'];

@Component({
  selector: 'app-runs-table',
  imports: [DecimalPipe],
  template: `
    @for (g of groups(); track g.name) {
      <h3>{{ g.name }} <span class="count">{{ g.runs.length }}</span></h3>
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Ref</th><th>Stage</th><th>Node</th><th>PR</th><th>Review / CI</th>
              <th>Cost</th><th>Last note</th><th>Updated</th><th>Action</th>
            </tr>
          </thead>
          <tbody>
            @for (r of g.runs; track r.ref) {
              <tr>
                <td><a [href]="r.issueUrl" target="_blank" rel="noopener">{{ r.ref }}</a></td>
                <td>{{ r.stage }}</td>
                <td>{{ r.node }}</td>
                <td>@if (r.pr) { <a [href]="prUrl(r)" target="_blank" rel="noopener">#{{ r.pr }}</a> }</td>
                <td>{{ r.reviewRound }} / {{ r.ciRound }}</td>
                <td>\${{ r.costUsd | number: '1.2-2' }}</td>
                <td class="note">{{ r.lastNote }}</td>
                <td>{{ r.updatedAt }}</td>
                <td>
                  @if (stoppable(r)) {
                    <button type="button" [disabled]="svc.busy()" [attr.aria-label]="'Stop ' + r.ref" (click)="stop(r)">Stop</button>
                  }
                  @if (resumable(r)) {
                    <button type="button" [disabled]="svc.busy()" [attr.aria-label]="'Resume ' + r.ref" (click)="resume(r)">Resume</button>
                  }
                </td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    }
    @if (groups().length === 0) {
      <p class="muted">No runs.</p>
    }
  `,
})
export class RunsTable {
  protected readonly svc = inject(LocalService);
  readonly runs = input.required<RunView[]>();
  readonly groups = computed(() =>
    GROUPS.map((name) => ({ name, runs: this.runs().filter((r) => r.group === name) })).filter(
      (g) => g.runs.length > 0,
    ),
  );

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
