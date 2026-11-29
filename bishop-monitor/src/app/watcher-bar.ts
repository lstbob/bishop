import { Component, input } from '@angular/core';
import { DecimalPipe } from '@angular/common';
import { Watcher } from './models';

@Component({
  selector: 'app-watcher-bar',
  imports: [DecimalPipe],
  template: `
    <div class="bar" data-testid="watcher-bar">
      <span class="item"><b>Service</b> {{ watcher().activeState }} / {{ watcher().subState }}</span>
      <span class="item"><b>PID</b> {{ watcher().mainPid ?? '-' }}</span>
      <span class="item"><b>Since</b> {{ watcher().since || '-' }}</span>
      <span class="badge" [class.bad]="circuitOpen()" [class.ok]="!circuitOpen()">
        Circuit {{ circuitOpen() ? 'OPEN' : 'closed' }}
      </span>
      <span class="item"><b>Cost today</b> \${{ costToday() | number: '1.2-2' }}</span>
    </div>
  `,
  styles: `
    .bar { display: flex; flex-wrap: wrap; gap: 1rem; align-items: center; padding: 0.75rem 1rem;
      background: var(--surface); border: 1px solid var(--border); border-radius: 8px; }
    .badge { padding: 0.15rem 0.6rem; border-radius: 999px; font-weight: 600; color: #fff; }
    .badge.bad { background: var(--bad); }
    .badge.ok { background: var(--ok); }
  `,
})
export class WatcherBar {
  readonly watcher = input.required<Watcher>();
  readonly circuitOpen = input.required<boolean>();
  readonly costToday = input.required<number>();
}
