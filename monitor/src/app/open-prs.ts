import { Component, computed, input } from '@angular/core';
import { GhPr, GithubData } from './models';

interface OpenPrRow extends GhPr {
  repo: string;
}

@Component({
  selector: 'app-open-prs',
  template: `
    <h3>Open pull requests ({{ rows().length }})</h3>
    @if (rows().length === 0) {
      <p class="muted">No open pull requests.</p>
    } @else {
      <div class="scroll">
        <table>
          <thead>
            <tr>
              <th>Repository</th><th>PR</th><th>Title</th><th>Branches</th>
              <th>Checks</th><th>Draft</th><th>Updated</th>
            </tr>
          </thead>
          <tbody>
            @for (p of rows(); track p.repo + '#' + p.number) {
              <tr>
                <td>{{ shortName(p.repo) }}</td>
                <td><a [href]="p.url" target="_blank" rel="noopener">#{{ p.number }}</a></td>
                <td>{{ p.title }}</td>
                <td>{{ p.headRefName }} → {{ p.baseRefName }}</td>
                <td><span class="dot" [class]="p.checks" [title]="'checks: ' + p.checks"></span>{{ p.checks }}</td>
                <td>{{ p.isDraft ? 'draft' : '' }}</td>
                <td>{{ p.updatedAt }}</td>
              </tr>
            }
          </tbody>
        </table>
      </div>
    }
  `,
})
export class OpenPrs {
  readonly data = input.required<GithubData>();
  readonly rows = computed<OpenPrRow[]>(() =>
    this.data()
      .repos.flatMap((r) => r.prs.map((p) => ({ ...p, repo: r.repo })))
      .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)),
  );

  shortName(repo: string): string {
    return repo.slice(repo.indexOf('/') + 1);
  }
}
