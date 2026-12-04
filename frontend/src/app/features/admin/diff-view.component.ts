import { Component, computed, input } from '@angular/core';
import { TranslatePipe } from '../../core/i18n/i18n.service';

export interface DiffRow {
  key: string;
  change: boolean;
  /** The caller may not read the values (confidential field). */
  redacted: boolean;
  old: string;
  new: string;
}

function show(v: unknown): string {
  if (v === null || v === undefined) return '∅';
  return typeof v === 'string' ? v : JSON.stringify(v);
}

/** Change-event diff as rows: `{field: {old, new}}` pairs, or plain values for other event payloads. */
export function diffRows(diff: Record<string, unknown> | null | undefined): DiffRow[] {
  return Object.entries(diff ?? {}).map(([key, value]) => {
    if (value && typeof value === 'object' && !Array.isArray(value) && ('old' in value || 'new' in value)) {
      const v = value as { old?: unknown; new?: unknown; redacted?: boolean };
      return { key, change: true, redacted: v.redacted === true, old: show(v.old), new: show(v.new) };
    }
    return { key, change: false, redacted: false, old: '', new: show(value) };
  });
}

/** Compact rendering of a change-event diff. */
@Component({
  selector: 'app-diff-view',
  imports: [TranslatePipe],
  template: `
    @if (rows().length) {
      <dl class="kv small">
        @for (r of rows(); track r.key) {
          <dt class="mono">{{ r.key }}</dt>
          <dd>
            @if (r.redacted) {
              <span class="redacted"><i class="pi pi-eye-slash" aria-hidden="true"></i> {{ 'fields.redacted' | t }}</span>
            } @else if (r.change) {
              <span class="diff-old">{{ r.old }}</span>
              <span aria-hidden="true"> → </span>
              <span class="sr-only">{{ 'admin.audit.changedTo' | t }}</span>
              <span class="diff-new">{{ r.new }}</span>
            } @else {
              <span class="mono">{{ r.new }}</span>
            }
          </dd>
        }
      </dl>
    }
  `,
})
export class DiffViewComponent {
  readonly diff = input<Record<string, unknown> | null>(null);
  protected readonly rows = computed(() => diffRows(this.diff()));
}
