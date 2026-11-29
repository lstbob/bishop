import { Component, input } from '@angular/core';

@Component({
  selector: 'app-log-view',
  template: `
    <details>
      <summary>Watcher log ({{ lines().length }} lines)</summary>
      <pre class="log">{{ lines().join('\n') }}</pre>
    </details>
  `,
  styles: `
    .log { max-height: 24rem; overflow: auto; margin: 0.5rem 0 0; padding: 0.75rem;
      background: var(--surface); border: 1px solid var(--border); border-radius: 8px;
      font: 0.78rem/1.4 ui-monospace, monospace; white-space: pre-wrap; word-break: break-all; }
  `,
})
export class LogView {
  readonly lines = input.required<string[]>();
}
