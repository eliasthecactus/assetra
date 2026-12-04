import { Component, computed, inject, input } from '@angular/core';
import { AttributeSource } from '../../api/models';
import { I18n } from '../../core/i18n/i18n.service';

/** Small badge naming where a value came from (`ui`, `api`, `import`, `connector:x`, `ai`). */
@Component({
  selector: 'app-source-badge',
  template: `
    @if (source(); as s) {
      <span class="source-badge" [title]="title()" [attr.aria-label]="title()">
        @if (s.locked) {
          <i class="pi pi-lock" aria-hidden="true"></i>
        }
        {{ label() }}
      </span>
    }
  `,
})
export class SourceBadgeComponent {
  private readonly i18n = inject(I18n);

  readonly source = input<AttributeSource | null | undefined>(null);

  protected readonly label = computed(() => {
    const s = this.source()?.source ?? '';
    return this.i18n.tOr(`assets.sources.${s}`, s);
  });

  protected readonly title = computed(() => {
    const s = this.source();
    if (!s) return '';
    return this.i18n.t(s.locked ? 'assets.sourceTitleLocked' : 'assets.sourceTitle', {
      source: this.label(),
      at: this.i18n.dateTime(s.observed_at),
    });
  });
}
