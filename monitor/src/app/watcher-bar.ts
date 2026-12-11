import { Component, computed, inject, input } from '@angular/core';
import { DecimalPipe } from '@angular/common';
import { LocalService } from './data.service';
import { PauseState, Thresholds, Usage, Watcher } from './models';

const WINDOW_LABELS: Record<string, string> = { five_hour: '5-hour', seven_day: '7-day' };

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
    <div class="bar usage" data-testid="usage">
      <b>Usage</b>
      @for (w of windows(); track w.name) {
        @if (w.expired) {
          <span class="item meter stale" data-testid="usage-window-reset">{{ w.label }} reset at {{ w.resets }}</span>
        } @else {
          <span class="item meter" [class.old]="old()" [class.warn]="w.level === 'warn'" [class.bad]="w.level === 'bad'">
            {{ w.label }} {{ w.percent }}%
            <span class="track" aria-hidden="true"><span class="fill" [style.width.%]="w.percent"></span></span>
          </span>
        }
      } @empty {
        <span class="muted">No usage data</span>
      }
      @if (age(); as age) {
        @if (old()) {
          <span class="item warn-text" data-testid="usage-age">read {{ age }} (old)</span>
        } @else {
          <span class="muted" data-testid="usage-age">read {{ age }}</span>
        }
      }
      <button type="button" data-testid="usage-refresh" [disabled]="svc.busy()" (click)="svc.refreshUsage()">Refresh usage</button>
      <span class="badge" [class]="'badge ' + status()" data-testid="gate-status">
        Gate {{ status() }}
      </span>
      @if (pause()?.reason; as reason) {
        <span class="item">{{ reason }}</span>
      }
      @if (status() === 'paused') {
        <button type="button" [disabled]="svc.busy()" (click)="approve()">Approve and continue</button>
      } @else {
        <button type="button" [disabled]="svc.busy()" (click)="pauseBishop()">Pause bishop</button>
      }
    </div>
  `,
  styles: `
    .bar { display: flex; flex-wrap: wrap; gap: 1rem; align-items: center; padding: 0.75rem 1rem;
      background: var(--surface); border: 1px solid var(--border); border-radius: 8px; }
    .usage { margin-top: 0.5rem; }
    .badge { padding: 0.15rem 0.6rem; border-radius: 999px; font-weight: 600; color: #fff; background: var(--muted); }
    .badge.bad, .badge.paused { background: var(--bad); }
    .badge.ok, .badge.approved { background: var(--ok); }
    .badge.warn { background: var(--warn); }
    .meter { display: inline-flex; align-items: center; gap: 0.4rem; }
    .track { display: inline-block; width: 4rem; height: 0.5rem; border-radius: 999px;
      background: var(--border); overflow: hidden; }
    .fill { display: block; height: 100%; background: var(--ok); }
    .meter.stale { color: var(--muted); }
    .meter.old { color: var(--muted); }
    .meter.old .fill { background: var(--muted); }
    .warn-text { color: var(--warn); }
    .meter.warn .fill { background: var(--warn); }
    .meter.bad .fill { background: var(--bad); }
  `,
})
export class WatcherBar {
  protected readonly svc = inject(LocalService);
  readonly watcher = input.required<Watcher>();
  readonly circuitOpen = input.required<boolean>();
  readonly costToday = input.required<number>();
  readonly usage = input<Usage | null>(null);
  readonly pause = input<PauseState | null>(null);
  readonly thresholds = input<Thresholds>({ pauseAt: 0.7, warnAt: 0.6, idleProbeMinutes: 30 });

  protected readonly status = computed(() => this.pause()?.status ?? 'ok');
  protected readonly windows = computed(() =>
    (this.usage()?.windows ?? []).map((w) => ({
      name: w.name,
      label: WINDOW_LABELS[w.name] ?? w.name,
      expired: !!w.resets_at && w.resets_at * 1000 <= Date.now(),
      resets: w.resets_at
        ? new Date(w.resets_at * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false })
        : '',
      percent: Math.round(w.utilization * 100),
      level:
        w.utilization >= this.thresholds().pauseAt
          ? 'bad'
          : w.utilization >= this.thresholds().warnAt
            ? 'warn'
            : 'ok',
    })),
  );

  protected readonly old = computed(() => {
    const at = this.usage()?.at;
    if (!at) return false;
    return (Date.now() - new Date(at).getTime()) / 60000 >= this.thresholds().idleProbeMinutes;
  });

  protected readonly age = computed(() => {
    const at = this.usage()?.at;
    if (!at) return '';
    const minutes = Math.max(0, Math.floor((Date.now() - new Date(at).getTime()) / 60000));
    if (minutes < 1) return 'just now';
    return minutes < 60 ? `${minutes} min ago` : `${Math.floor(minutes / 60)} h ago`;
  });

  protected pauseBishop(): void {
    if (confirm('Pause bishop? It starts no new agent calls until you approve.')) this.svc.pause();
  }

  protected approve(): void {
    if (confirm('Approve bishop to continue after the usage pause?')) this.svc.approve();
  }
}
