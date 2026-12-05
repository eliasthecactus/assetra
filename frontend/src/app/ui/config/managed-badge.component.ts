import { Component, computed, inject, input } from '@angular/core';
import { MessageModule } from 'primeng/message';
import { TooltipModule } from 'primeng/tooltip';
import { ConfigManagedKind } from '../../api/models';
import { ConfigStatusService, ManagedKey } from '../../core/config-status.service';
import { TranslatePipe } from '../../core/i18n/i18n.service';

/**
 * "Managed by assetra.yaml" badge, shown only when config as code defines the object. Editing stays
 * allowed; the tooltip explains that the file wins at the next restart. The page loads the status
 * (`ConfigStatusService.load()`).
 */
@Component({
  selector: 'app-managed-badge',
  imports: [TooltipModule, TranslatePipe],
  template: `
    @if (managed()) {
      <span
        class="managed-badge"
        tabindex="0"
        data-testid="managed-badge"
        [pTooltip]="'configAsCode.message' | t"
        tooltipPosition="top"
      >
        <i class="pi pi-file-edit" aria-hidden="true"></i>
        {{ 'configAsCode.badge' | t }}
        <span class="sr-only">: {{ 'configAsCode.message' | t }}</span>
      </span>
    }
  `,
  styles: `
    :host {
      display: contents;
    }
    .managed-badge {
      display: inline-flex;
      align-items: center;
      gap: 0.25rem;
      margin-left: 0.35rem;
      padding: 0 0.4rem;
      border-radius: 999px;
      border: 1px solid var(--p-primary-color);
      color: var(--p-primary-color);
      font-size: 0.7rem;
      font-weight: 500;
      line-height: 1.5;
      white-space: nowrap;
      vertical-align: middle;
      cursor: help;
      i {
        font-size: 0.7rem;
      }
    }
  `,
})
export class ManagedBadgeComponent {
  private readonly config = inject(ConfigStatusService);

  readonly kind = input.required<ConfigManagedKind>();
  /** Identifier(s) of the object; any match counts (org units: id and name). */
  readonly key = input<ManagedKey>(null);

  protected readonly managed = computed(() => this.config.isManaged(this.kind(), this.key()));
}

/** Inline warning for the edit form of an object defined in `assetra.yaml`. */
@Component({
  selector: 'app-managed-warning',
  imports: [MessageModule, TranslatePipe],
  template: `
    @if (managed()) {
      <p-message severity="warn" icon="pi pi-file-edit" data-testid="managed-warning" [text]="'configAsCode.message' | t" />
    }
  `,
  styles: `
    :host {
      display: contents;
    }
  `,
})
export class ManagedWarningComponent {
  private readonly config = inject(ConfigStatusService);

  readonly kind = input.required<ConfigManagedKind>();
  readonly key = input<ManagedKey>(null);

  protected readonly managed = computed(() => this.config.isManaged(this.kind(), this.key()));
}
