import { Component, OnDestroy, OnInit, computed, inject } from '@angular/core';
import { CloudService, GithubService, LocalService } from './data.service';
import { CloudPanel } from './cloud-panel';
import { GithubPanel } from './github-panel';
import { OpenPrs } from './open-prs';
import { LogView } from './log-view';
import { ProcessList } from './process-list';
import { RunsTable } from './runs-table';
import { WatcherBar } from './watcher-bar';

@Component({
  selector: 'app-root',
  imports: [WatcherBar, RunsTable, ProcessList, GithubPanel, LogView, OpenPrs, CloudPanel],
  templateUrl: './app.html',
  styleUrl: './app.css',
})
export class App implements OnInit, OnDestroy {
  protected readonly local = inject(LocalService);
  protected readonly github = inject(GithubService);
  protected readonly cloud = inject(CloudService);
  protected readonly errors = computed(() =>
    [this.local.error(), this.github.error(), this.cloud.error()].filter((e): e is string => !!e),
  );
  private timers: ReturnType<typeof setInterval>[] = [];

  ngOnInit(): void {
    this.refreshAll();
    this.timers = [
      setInterval(() => this.local.refresh(), 10_000),
      setInterval(() => this.github.refresh(), 60_000),
      setInterval(() => this.cloud.refresh(), 30_000),
    ];
  }

  ngOnDestroy(): void {
    this.timers.forEach(clearInterval);
  }

  protected refreshAll(): void {
    this.local.refresh();
    this.github.refresh();
    this.cloud.refresh();
  }
}
