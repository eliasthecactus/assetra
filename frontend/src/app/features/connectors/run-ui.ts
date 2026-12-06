import { Component, computed, inject, input } from '@angular/core';
import { TagModule } from 'primeng/tag';
import { ConnectorRunStatus, JobRunStatus, RunCounts } from '../../api/models';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';

export type Severity = 'success' | 'info' | 'warn' | 'danger' | 'secondary' | 'contrast';

export function runSeverity(status: ConnectorRunStatus | JobRunStatus | string | null | undefined): Severity {
  switch (status) {
    case 'succeeded':
      return 'success';
    case 'completed_with_errors':
    case 'retried':
      return 'warn';
    case 'failed':
      return 'danger';
    case 'running':
    case 'queued':
      return 'info';
    default:
      return 'secondary';
  }
}

/** Duration in a compact form (`850 ms`, `12.4 s`, `3 min 5 s`, `1 h 2 min`). */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  const min = Math.floor(s / 60);
  if (min < 60) return `${min} min ${Math.round(s % 60)} s`;
  return `${Math.floor(min / 60)} h ${min % 60} min`;
}

/** Status chip for connector and job runs. */
@Component({
  selector: 'app-run-status',
  imports: [TagModule, TranslatePipe],
  template: `
    @if (status(); as s) {
      <span class="run-status">
        <p-tag [severity]="severity()" [value]="'runs.status.' + s | t" [icon]="icon()" [attr.data-status]="s" data-testid="run-status" />
        @if (dryRun()) {
          <p-tag severity="secondary" [value]="'runs.dryRun' | t" data-testid="run-dry" />
        }
        @if (partial()) {
          <p-tag severity="secondary" [value]="'runs.partial' | t" />
        }
      </span>
    }
  `,
  styles: `
    .run-status {
      display: inline-flex;
      gap: 0.25rem;
      flex-wrap: wrap;
    }
  `,
})
export class RunStatusComponent {
  readonly status = input<ConnectorRunStatus | JobRunStatus | null | undefined>(null);
  readonly dryRun = input(false);
  readonly partial = input(false);
  protected readonly severity = computed(() => runSeverity(this.status()));
  protected readonly icon = computed(() => (this.status() === 'running' ? 'pi pi-spin pi-spinner' : undefined));
}

/** Counts shown in the compact form, in this order (only non-zero ones besides errors). */
export const COMPACT_COUNTS: (keyof RunCounts)[] = ['created', 'updated', 'proposed', 'stale', 'errors'];

/** The full grid: every count of the contract. */
export const ALL_COUNTS: (keyof RunCounts)[] = [
  'seen',
  'matched',
  'created',
  'updated',
  'unchanged',
  'proposed',
  'skipped',
  'errors',
  'warnings',
  'stale',
  'unstale',
  'relations_created',
  'relations_removed',
  'fields_locked',
  'fields_conflicting',
];

/** Run counts: compact (created / updated / proposed / stale / errors) or as a full grid. */
@Component({
  selector: 'app-run-counts',
  imports: [TranslatePipe],
  template: `
    @if (counts(); as c) {
      @if (full()) {
        <dl class="counts-grid" data-testid="run-counts-grid">
          @for (k of all; track k) {
            <div class="count" [class.bad]="k === 'errors' && c[k] > 0" [class.warn]="k === 'warnings' && c[k] > 0" [attr.data-count]="k">
              <dt>{{ 'runs.counts.' + k | t }}</dt>
              <dd>{{ c[k] }}</dd>
            </div>
          }
        </dl>
      } @else {
        <span class="counts-compact small" data-testid="run-counts" [attr.aria-label]="summary()">
          @for (k of compact(); track k) {
            <span class="c" [class.bad]="k === 'errors' && c[k] > 0" [attr.data-count]="k" [title]="'runs.counts.' + k | t">
              <i [class]="icons[k]" aria-hidden="true"></i>{{ c[k] }}
            </span>
          } @empty {
            <span class="muted">{{ 'runs.noChanges' | t }}</span>
          }
        </span>
      }
    }
  `,
  styles: `
    .counts-compact {
      display: inline-flex;
      gap: 0.6rem;
      flex-wrap: wrap;
      .c {
        display: inline-flex;
        align-items: center;
        gap: 0.2rem;
      }
      i {
        font-size: 0.75rem;
        color: var(--p-text-muted-color);
      }
    }
    .bad,
    .bad i {
      color: var(--p-red-600) !important;
      font-weight: 600;
    }
    .warn {
      color: var(--p-orange-600);
    }
    .counts-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr));
      gap: 0.5rem;
      margin: 0;
      .count {
        border: 1px solid var(--p-content-border-color);
        border-radius: var(--app-radius);
        padding: 0.4rem 0.6rem;
      }
      dt {
        font-size: 0.75rem;
        color: var(--p-text-muted-color);
      }
      dd {
        margin: 0;
        font-size: 1.15rem;
        font-weight: 600;
      }
    }
  `,
})
export class RunCountsComponent {
  private readonly i18n = inject(I18n);

  readonly counts = input<RunCounts | null | undefined>(null);
  readonly full = input(false);

  protected readonly all = ALL_COUNTS;
  protected readonly icons: Partial<Record<keyof RunCounts, string>> = {
    created: 'pi pi-plus',
    updated: 'pi pi-pencil',
    proposed: 'pi pi-inbox',
    stale: 'pi pi-clock',
    errors: 'pi pi-exclamation-circle',
  };

  protected readonly compact = computed(() => {
    const c = this.counts();
    if (!c) return [];
    return COMPACT_COUNTS.filter((k) => (c[k] ?? 0) > 0);
  });

  protected readonly summary = computed(() => {
    const c = this.counts();
    if (!c) return '';
    return COMPACT_COUNTS.map((k) => `${this.i18n.t(`runs.counts.${k}`)}: ${c[k] ?? 0}`).join(', ');
  });
}
