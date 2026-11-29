import { Component, input } from '@angular/core';
import { ProcessInfo } from './models';

@Component({
  selector: 'app-process-list',
  template: `
    @if (processes().length === 0) {
      <p class="muted">No processes.</p>
    } @else {
      <div class="scroll">
        <table>
          <thead><tr><th>PID</th><th>Elapsed (s)</th><th>Command</th></tr></thead>
          <tbody>
            @for (p of processes(); track p.pid) {
              <tr><td>{{ p.pid }}</td><td>{{ p.elapsedSec }}</td><td class="mono">{{ p.args }}</td></tr>
            }
          </tbody>
        </table>
      </div>
    }
  `,
})
export class ProcessList {
  readonly processes = input.required<ProcessInfo[]>();
}
