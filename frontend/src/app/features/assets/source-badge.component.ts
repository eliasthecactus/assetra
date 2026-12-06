import { Component, computed, inject, input } from '@angular/core';
import { FieldProvenance } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';

/** Connector instance id of a `connector:<id>` source, else null. */
export function connectorIdOf(source: string | null | undefined): string | null {
  return source?.startsWith('connector:') ? source.slice('connector:'.length) || null : null;
}

/**
 * Provenance badge of a field value: where it came from (`ui`, `api`, `import`, `config`, a connector by name),
 * when, which connector run, and whether the field is locked against connectors (who, when, why).
 */
@Component({
  selector: 'app-source-badge',
  template: `
    @if (show()) {
      <span
        class="source-badge"
        [class.connector]="isConnector()"
        [class.locked]="locked()"
        [title]="title()"
        [attr.aria-label]="title()"
        [attr.data-source]="source()?.source ?? null"
        data-testid="provenance"
      >
        @if (locked()) {
          <i class="pi pi-lock" aria-hidden="true" data-testid="provenance-lock"></i>
        }
        @if (isConnector()) {
          <i class="pi pi-sync" aria-hidden="true"></i>
        }
        {{ label() }}
      </span>
    }
  `,
  styles: `
    .source-badge.connector {
      border-color: var(--p-primary-color);
      color: var(--p-primary-color);
    }
    .source-badge i {
      font-size: 0.65rem;
    }
  `,
})
export class SourceBadgeComponent {
  private readonly i18n = inject(I18n);

  readonly source = input<FieldProvenance | null | undefined>(null);

  protected readonly locked = computed(() => !!this.source()?.locked);
  protected readonly isConnector = computed(() => !!connectorIdOf(this.source()?.source));
  /** A lock without any write yet still shows (connectors will never fill the field). */
  protected readonly show = computed(() => {
    const s = this.source();
    return !!s && (!!s.source || s.locked);
  });

  protected readonly label = computed(() => {
    const s = this.source();
    if (!s?.source) return '';
    const connectorId = connectorIdOf(s.source);
    if (connectorId) return s.connector?.name ?? connectorId;
    return this.i18n.tOr(`assets.sources.${s.source}`, s.source);
  });

  protected readonly title = computed(() => {
    const s = this.source();
    if (!s) return '';
    const parts: string[] = [];
    if (s.source) {
      const connectorId = connectorIdOf(s.source);
      const source = connectorId
        ? this.i18n.t('assets.provenance.connector', { name: s.connector?.name ?? connectorId, kind: s.connector?.kind ?? '?' })
        : this.label();
      parts.push(this.i18n.t('assets.sourceTitle', { source, at: this.i18n.dateTime(s.observed_at) }));
      if (s.run_id) parts.push(this.i18n.t('assets.provenance.run', { id: s.run_id }));
    }
    if (s.locked) {
      parts.push(
        s.locked_by || s.locked_at
          ? this.i18n.t('assets.provenance.lockedBy', { who: s.locked_by?.display_name ?? '?', at: this.i18n.dateTime(s.locked_at) })
          : this.i18n.t('assets.provenance.locked'),
      );
      if (s.lock_reason) parts.push(this.i18n.t('assets.provenance.lockReason', { reason: s.lock_reason }));
    }
    return parts.join(' · ');
  });
}
