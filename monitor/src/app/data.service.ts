import { HttpClient } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { CloudData, ControlResult, GithubData, LocalData, LogData } from './models';

@Injectable({ providedIn: 'root' })
export class LocalService {
  private readonly http = inject(HttpClient);
  readonly data = signal<LocalData | null>(null);
  readonly log = signal<string[]>([]);
  readonly error = signal<string | null>(null);
  readonly notice = signal<string | null>(null);
  readonly busy = signal(false);

  stopRun(ref: string): void {
    this.control('/api/runs/stop', { ref });
  }

  resumeRun(ref: string): void {
    this.control('/api/runs/resume', { ref });
  }

  pause(): void {
    this.control('/api/pause', {});
  }

  approve(): void {
    this.control('/api/approve', {});
  }

  refreshUsage(): void {
    this.control('/api/usage/refresh', {});
  }

  private control(url: string, body: object): void {
    this.busy.set(true);
    this.notice.set(null);
    this.http
      .post<ControlResult>(url, body, {
        headers: { 'X-Bishop-Monitor': '1', 'Content-Type': 'application/json' },
      })
      .subscribe({
        next: (r) => {
          this.busy.set(false);
          this.error.set(null);
          this.notice.set(r.output || 'Done.');
          this.refresh();
        },
        error: (e) => {
          this.busy.set(false);
          this.error.set(`Control failed: ${e.error?.output || e.error?.error || e.message}`);
          this.refresh();
        },
      });
  }

  refresh(): void {
    this.http.get<LocalData>('/api/local').subscribe({
      next: (d) => {
        this.data.set(d);
        this.error.set(null);
      },
      error: (e) => this.error.set(`Local API failed: ${e.message}`),
    });
    this.http.get<LogData>('/api/log').subscribe({
      next: (d) => this.log.set(d.lines),
      error: (e) => this.error.set(`Log API failed: ${e.message}`),
    });
  }
}

@Injectable({ providedIn: 'root' })
export class GithubService {
  private readonly http = inject(HttpClient);
  readonly data = signal<GithubData | null>(null);
  readonly error = signal<string | null>(null);

  refresh(): void {
    this.http.get<GithubData>('/api/github').subscribe({
      next: (d) => {
        this.data.set(d);
        this.error.set(null);
      },
      error: (e) => this.error.set(`GitHub API failed: ${e.message}`),
    });
  }
}

@Injectable({ providedIn: 'root' })
export class CloudService {
  private readonly http = inject(HttpClient);
  readonly data = signal<CloudData | null>(null);
  readonly error = signal<string | null>(null);
  readonly notice = signal<string | null>(null);
  readonly busy = signal(false);

  refresh(): void {
    this.http.get<CloudData>('/api/cloud').subscribe({
      next: (d) => {
        this.data.set(d);
        this.error.set(null);
      },
      error: (e) => this.error.set(`Cloud API failed: ${e.message}`),
    });
  }

  start(): void {
    this.busy.set(true);
    this.notice.set(null);
    this.http
      .post<ControlResult>('/api/cloud/start', {}, {
        headers: { 'X-Bishop-Monitor': '1', 'Content-Type': 'application/json' },
      })
      .subscribe({
        next: (r) => {
          this.busy.set(false);
          this.error.set(null);
          this.notice.set(r.output);
          this.refresh();
        },
        error: (e) => {
          this.busy.set(false);
          this.error.set(`Cloud start failed: ${e.error?.output || e.error?.error || e.message}`);
        },
      });
  }
}
