import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { AdminApi } from '../../api/admin.api';
import { AdminSettings, LocalLoginPolicy } from '../../api/models';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';
import { ConfigStatusPanelComponent } from '../../ui/config/config-status-panel.component';
import { ManagedBadgeComponent } from '../../ui/config/managed-badge.component';

/** Instance settings: base URL, local login policy and session lifetimes, plus the config-as-code status. */
@Component({
  selector: 'app-admin-settings-page',
  imports: [
    FormsModule,
    ButtonModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TranslatePipe,
    ConfigStatusPanelComponent,
    ManagedBadgeComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.settings.title' | t }}</h1></div>
      </header>
      <app-config-status-panel />
      @if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      } @else if (!original()) {
        <p class="muted">{{ 'common.loading' | t }}</p>
      } @else {
        <form class="panel stack" (ngSubmit)="save()" novalidate>
          <div class="form-grid">
            <div class="field wide">
              <span class="label-row">
                <label for="set-base-url" class="required">{{ 'admin.settings.baseUrl' | t }}</label>
                <app-managed-badge kind="settings" key="base_url" />
              </span>
              <input
                id="set-base-url"
                name="base_url"
                type="url"
                pInputText
                class="mono"
                [(ngModel)]="draft.base_url"
                required
                [invalid]="!!errors()['base_url']"
                aria-describedby="set-base-url-help"
                [fluid]="true"
              />
              <span class="help" id="set-base-url-help">{{ errors()['base_url'] || ('admin.settings.baseUrlHelp' | t) }}</span>
            </div>
            <div class="field">
              <span class="label-row">
                <label for="set-local-login">{{ 'admin.settings.localLogin' | t }}</label>
                <app-managed-badge kind="settings" key="local_login" />
              </span>
              <p-select
                inputId="set-local-login"
                name="local_login"
                [options]="policyOptions()"
                optionLabel="label"
                optionValue="value"
                [(ngModel)]="draft.local_login"
                appendTo="body"
                [fluid]="true"
              />
              <span class="help">{{ 'admin.settings.localLoginHelp' | t }}</span>
            </div>
            <div class="field">
              <span class="label-row">
                <label for="set-idle">{{ 'admin.settings.idleMinutes' | t }}</label>
                <app-managed-badge kind="settings" key="session_idle_minutes" />
              </span>
              <input
                id="set-idle"
                name="idle"
                type="number"
                min="1"
                step="1"
                pInputText
                [(ngModel)]="draft.session_idle_minutes"
                [invalid]="!!errors()['session_idle_minutes']"
              />
              @if (errors()['session_idle_minutes']) {
                <span class="error-text">{{ errors()['session_idle_minutes'] }}</span>
              }
            </div>
            <div class="field">
              <span class="label-row">
                <label for="set-absolute">{{ 'admin.settings.absoluteHours' | t }}</label>
                <app-managed-badge kind="settings" key="session_absolute_hours" />
              </span>
              <input
                id="set-absolute"
                name="absolute"
                type="number"
                min="1"
                step="1"
                pInputText
                [(ngModel)]="draft.session_absolute_hours"
                [invalid]="!!errors()['session_absolute_hours']"
              />
              @if (errors()['session_absolute_hours']) {
                <span class="error-text">{{ errors()['session_absolute_hours'] }}</span>
              }
            </div>
          </div>
          @if (draft.local_login === 'break_glass_only' && original()!.local_login !== 'break_glass_only') {
            <p-message severity="warn" [text]="'admin.settings.breakGlassWarning' | t" />
          }
          @if (error()) {
            <p-message severity="error" [text]="error()!" />
          }
          <div class="form-actions">
            <p-button type="button" [label]="'common.reset' | t" severity="secondary" [text]="true" (onClick)="reset()" />
            <p-button type="submit" [label]="'common.save' | t" icon="pi pi-check" [loading]="busy()" />
          </div>
        </form>
      }
    </section>
  `,
  styles: `
    .label-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.25rem;
      label {
        font-weight: 500;
        font-size: 0.875rem;
      }
    }
    app-config-status-panel {
      display: block;
      margin-bottom: 1rem;
    }
  `,
})
export class SettingsPage implements OnInit {
  private readonly admin = inject(AdminApi);
  private readonly i18n = inject(I18n);
  private readonly toast = inject(MessageService);
  private readonly config = inject(ConfigStatusService);

  protected readonly original = signal<AdminSettings | null>(null);
  protected draft: AdminSettings = {
    base_url: '',
    local_login: 'all',
    session_idle_minutes: 0,
    session_absolute_hours: 0,
  };
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly errors = signal<Record<string, string>>({});

  protected readonly policyOptions = computed(() => {
    this.i18n.lang();
    const policies: LocalLoginPolicy[] = ['all', 'break_glass_only'];
    return policies.map((value) => ({ value, label: this.i18n.t(`admin.settings.policy.${value}`) }));
  });

  async ngOnInit(): Promise<void> {
    void this.config.load();
    try {
      this.original.set(await this.admin.settings());
      this.reset();
    } catch (err) {
      this.loadError.set(problemMessage(problemOf(err)) || this.i18n.t('errors.loadFailed'));
    }
  }

  protected reset(): void {
    const o = this.original();
    if (o) this.draft = { ...o };
    this.errors.set({});
    this.error.set(null);
  }

  protected async save(): Promise<void> {
    const o = this.original();
    if (!o) return;
    const errs: Record<string, string> = {};
    if (!/^https?:\/\/\S+$/.test(this.draft.base_url.trim())) errs['base_url'] = this.i18n.t('validation.url');
    for (const key of ['session_idle_minutes', 'session_absolute_hours'] as const) {
      const n = Number(this.draft[key]);
      if (!Number.isInteger(n) || n < 1) errs[key] = this.i18n.t('validation.min', { min: 1 });
    }
    this.errors.set(errs);
    if (Object.keys(errs).length) return;

    const patch: Partial<AdminSettings> = {};
    if (this.draft.base_url.trim() !== o.base_url) patch.base_url = this.draft.base_url.trim();
    if (this.draft.local_login !== o.local_login) patch.local_login = this.draft.local_login;
    if (Number(this.draft.session_idle_minutes) !== o.session_idle_minutes)
      patch.session_idle_minutes = Number(this.draft.session_idle_minutes);
    if (Number(this.draft.session_absolute_hours) !== o.session_absolute_hours)
      patch.session_absolute_hours = Number(this.draft.session_absolute_hours);
    if (!Object.keys(patch).length) return;

    this.busy.set(true);
    this.error.set(null);
    try {
      this.original.set(await this.admin.updateSettings(patch, { silent: true }));
      this.reset();
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
    } catch (err) {
      const problem = problemOf(err);
      this.errors.set(fieldErrors(problem));
      this.error.set(problemMessage(problem) || problem?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }
}
