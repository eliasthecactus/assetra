import { Component, computed, inject } from '@angular/core';
import { MessageModule } from 'primeng/message';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';

/** Config-as-code status for the settings page: file, last apply, checksum and apply error. Hidden when disabled. */
@Component({
  selector: 'app-config-status-panel',
  imports: [MessageModule, TranslatePipe],
  template: `
    @if (status(); as s) {
      <section class="panel stack" data-testid="config-status" aria-labelledby="config-status-title">
        <h2 class="panel-title" id="config-status-title">
          <i class="pi pi-file-edit" aria-hidden="true"></i> {{ 'configAsCode.title' | t }}
        </h2>
        <p class="muted small">{{ 'configAsCode.intro' | t }}</p>
        <dl class="kv small">
          <dt>{{ 'configAsCode.path' | t }}</dt>
          <dd class="mono">{{ s.path || '–' }}</dd>
          <dt>{{ 'configAsCode.appliedAt' | t }}</dt>
          <dd>
            @if (s.applied_at) {
              <time [attr.datetime]="s.applied_at">{{ i18n.dateTime(s.applied_at) }}</time>
            } @else {
              {{ 'configAsCode.notApplied' | t }}
            }
          </dd>
          <dt>{{ 'configAsCode.sha256' | t }}</dt>
          <dd class="mono" [attr.title]="s.sha256">{{ shortSha() || '–' }}</dd>
        </dl>
        @if (s.error) {
          <p-message severity="error" data-testid="config-status-error">
            <div>
              <strong>{{ 'configAsCode.errorTitle' | t }}</strong>
              <div class="mono small error-detail">{{ s.error }}</div>
            </div>
          </p-message>
        }
      </section>
    }
  `,
  styles: `
    .error-detail {
      white-space: pre-wrap;
      word-break: break-word;
      margin-top: 0.25rem;
    }
  `,
})
export class ConfigStatusPanelComponent {
  private readonly config = inject(ConfigStatusService);
  protected readonly i18n = inject(I18n);

  protected readonly status = computed(() => {
    const s = this.config.status();
    return s?.enabled ? s : null;
  });
  /** First 12 hex digits, like a short git hash; the full value is in the title. */
  protected readonly shortSha = computed(() => this.status()?.sha256?.slice(0, 12) ?? '');
}
