import { Component, inject, input, signal } from '@angular/core';
import { DatePipe, DecimalPipe } from '@angular/common';
import { CloudService } from './data.service';
import { CloudData } from './models';
import { RunGraph } from './run-graph';

@Component({
  selector: 'app-cloud-panel',
  imports: [DatePipe, DecimalPipe, RunGraph],
  template: `
    <div class="bar" data-testid="cloud-bar">
      <span class="item"><b>Workflow</b> {{ data().repo ?? '-' }}</span>
      <span
        class="badge"
        data-testid="cloud-state"
        [class.ok]="data().watcher.state === 'active'"
        [class.warn]="data().watcher.state === 'queued'"
        [class.bad]="data().watcher.state === 'stopped'"
      >
        Watcher {{ data().watcher.state }}
      </span>
      @if (data().watcher.run; as r) {
        <span class="item"><b>Run</b> <a [href]="r.url" target="_blank" rel="noopener">#{{ r.id }}</a></span>
        <span class="item"><b>Since</b> {{ r.createdAt }}</span>
        <span class="item"><b>Step</b> {{ data().step ?? '-' }}</span>
      }
      @if (data().watcher.last; as l) {
        <span class="item">
          <b>Last finished run</b>
          <a [href]="l.url" target="_blank" rel="noopener">{{ l.conclusion ?? 'unknown' }}</a>
          {{ l.updatedAt }}
        </span>
      }
      @if (data().watcher.state === 'stopped' && data().repo) {
        <button type="button" [disabled]="svc.busy()" (click)="start()">Start cloud watcher</button>
      }
    </div>
    @if (data().error; as e) {
      <p class="error-text">{{ e }}</p>
    }
    <h3>Runs</h3>
    @if (data().items.length === 0) {
      <p class="muted">No cloud runs.</p>
    } @else {
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th></th><th>Ref</th><th>Title</th><th>State</th><th>Node</th><th>PR</th><th>Review / CI</th><th>Cost</th><th>Started</th><th>Finished</th><th>Updated</th>
            </tr>
          </thead>
          <tbody>
            @for (i of data().items; track i.ref) {
              <tr>
                <td>
                  <button type="button" class="expand" [attr.aria-expanded]="isOpen(i.ref)" [attr.aria-label]="(isOpen(i.ref) ? 'Hide stages of ' : 'Show stages of ') + i.ref" (click)="toggle(i.ref)">{{ isOpen(i.ref) ? '▾' : '▸' }}</button>
                </td>
                <td><a [href]="i.url" target="_blank" rel="noopener">{{ i.ref }}</a></td>
                <td>{{ i.title }}</td>
                <td>
                  <span class="chip" [class.bad]="i.state === 'Failed' || i.state === 'Needs human'">{{ i.state }}</span>
                </td>
                <td>{{ i.run?.node ?? '' }}</td>
                <td>
                  @if (i.pr; as p) {
                    <span class="dot" [class]="p.checks" [title]="'checks: ' + p.checks"></span>
                    <a [href]="p.url" target="_blank" rel="noopener">#{{ p.number }}</a>
                  }
                </td>
                <td>@if (i.run; as r) { {{ r.reviewRound }} / {{ r.ciRound }} }</td>
                <td>@if (i.run; as r) { \${{ r.costUsd | number: '1.2-2' }} }</td>
                <td>{{ i.run?.startedAt | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ i.run?.finishedAt | date: 'yyyy-MM-dd HH:mm' }}</td>
                <td>{{ i.run?.updatedAt ?? i.updatedAt | date: 'yyyy-MM-dd HH:mm' }}</td>
              </tr>
              @if (isOpen(i.ref)) {
                <tr class="graph-row"><td colspan="11">
                  @if (i.run; as r) {
                    <app-run-graph [run]="r" [graph]="data().graph" />
                  } @else {
                    <p class="muted">This run has no published steps. The cloud watcher publishes its steps when publish_state is on (bishop 0.7.13 or later).</p>
                  }
                </td></tr>
              }
            }
          </tbody>
        </table>
      </div>
    }
    <p class="muted">Expand a run (▸) to see its steps. GitHub gives the log of a cloud run only after the run ends. Open the run link for the live log.</p>
    <details>
      <summary>Log of the last finished cloud run ({{ data().log.length }} lines)</summary>
      <pre class="log">{{ data().log.join('\\n') }}</pre>
    </details>
  `,
  styles: `
    .bar { display: flex; flex-wrap: wrap; gap: 1rem; align-items: center; padding: 0.75rem 1rem;
      background: var(--surface); border: 1px solid var(--border); border-radius: 8px; }
    .badge { padding: 0.15rem 0.6rem; border-radius: 999px; font-weight: 600; color: #fff; background: var(--muted); }
    .badge.bad { background: var(--bad); }
    .badge.ok { background: var(--ok); }
    .badge.warn { background: var(--warn); }
    .log { max-height: 24rem; overflow: auto; margin: 0.5rem 0 0; padding: 0.75rem;
      background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
      font: 0.78rem/1.4 ui-monospace, monospace; white-space: pre-wrap; word-break: break-all; }
  `,
})
export class CloudPanel {
  protected readonly svc = inject(CloudService);
  readonly data = input.required<CloudData>();
  readonly expanded = signal<Set<string>>(new Set());

  toggle(ref: string): void {
    const next = new Set(this.expanded());
    if (!next.delete(ref)) next.add(ref);
    this.expanded.set(next);
  }

  isOpen(ref: string): boolean {
    return this.expanded().has(ref);
  }

  protected start(): void {
    if (confirm('Start the cloud watcher in GitHub Actions?')) this.svc.start();
  }
}
