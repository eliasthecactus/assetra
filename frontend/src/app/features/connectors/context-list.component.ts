import { Component, computed, input } from '@angular/core';

function show(v: unknown): string {
  if (v === null || v === undefined) return '–';
  if (Array.isArray(v)) return v.map((x) => (typeof x === 'string' ? x : JSON.stringify(x))).join(', ');
  return typeof v === 'string' ? v : JSON.stringify(v);
}

/** Connector-specific context (`AssetConnectorLink.context`, proposals) as key/value pairs. */
@Component({
  selector: 'app-context-list',
  template: `
    @if (rows().length) {
      <dl class="kv small context">
        @for (r of rows(); track r.key) {
          <dt class="mono">{{ r.key }}</dt>
          <dd>{{ r.value }}</dd>
        }
      </dl>
    } @else {
      <span class="muted">–</span>
    }
  `,
  styles: `
    .context {
      grid-template-columns: minmax(5rem, max-content) 1fr;
      gap: 0.1rem 0.6rem;
    }
  `,
})
export class ContextListComponent {
  readonly context = input<Record<string, unknown> | null | undefined>(null);
  protected readonly rows = computed(() => Object.entries(this.context() ?? {}).map(([key, v]) => ({ key, value: show(v) })));
}
