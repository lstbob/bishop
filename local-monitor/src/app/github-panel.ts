import { Component, computed, input } from '@angular/core';
import { GhRepo, GithubData } from './models';

@Component({
  selector: 'app-github-panel',
  template: `
    @for (r of repos(); track r.repo) {
      <article class="card">
        <h3>{{ r.repo }}</h3>
        @if (r.error) {
          <p class="error-text">{{ r.error }}</p>
        }
        @if (r.issues.length) {
          <h4>Issues</h4>
          <ul>
            @for (i of r.issues; track i.number) {
              <li>
                <a [href]="i.url" target="_blank" rel="noopener">#{{ i.number }} {{ i.title }}</a>
                @for (l of i.labels; track l) { <span class="chip">{{ l }}</span> }
              </li>
            }
          </ul>
        }
        @if (r.prs.length) {
          <h4>Pull requests</h4>
          <ul>
            @for (p of r.prs; track p.number) {
              <li>
                <span class="dot" [class]="p.checks" [title]="'checks: ' + p.checks"></span>
                <a [href]="p.url" target="_blank" rel="noopener">#{{ p.number }} {{ p.title }}</a>
                <span class="muted">{{ p.headRefName }} to {{ p.baseRefName }}{{ p.isDraft ? ' (draft)' : '' }}</span>
              </li>
            }
          </ul>
        }
        @if (r.runs.length) {
          <h4>Actions runs</h4>
          <ul>
            @for (a of r.runs; track a.databaseId) {
              <li>
                <a [href]="a.url" target="_blank" rel="noopener">{{ a.name }}</a>
                <span class="chip" [class.bad]="a.conclusion === 'failure'">{{ a.status === 'completed' ? a.conclusion : a.status }}</span>
                <span class="muted">{{ a.headBranch }} ({{ a.event }})</span>
              </li>
            }
          </ul>
        }
      </article>
    }
    @if (repos().length === 0) {
      <p class="muted">Nothing to show.</p>
    }
  `,
})
export class GithubPanel {
  readonly data = input.required<GithubData>();
  readonly repos = computed<GhRepo[]>(() =>
    this.data().repos.filter((r) => r.error || r.issues.length || r.prs.length || r.runs.length),
  );
}
