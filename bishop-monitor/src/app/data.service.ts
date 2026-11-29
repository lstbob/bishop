import { HttpClient } from '@angular/common/http';
import { Injectable, inject, signal } from '@angular/core';
import { GithubData, LocalData, LogData } from './models';

@Injectable({ providedIn: 'root' })
export class LocalService {
  private readonly http = inject(HttpClient);
  readonly data = signal<LocalData | null>(null);
  readonly log = signal<string[]>([]);
  readonly error = signal<string | null>(null);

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
