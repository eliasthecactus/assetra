import { Component, inject, OnInit, signal } from '@angular/core';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TagModule } from 'primeng/tag';
import { AdminApi } from '../../api/admin.api';
import { ModuleAdmin } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { ManagedBadgeComponent } from '../../ui/config/managed-badge.component';

/** Installed modules: enable/disable with dependency checks. */
@Component({
  selector: 'app-admin-modules-page',
  imports: [ButtonModule, MessageModule, TagModule, TranslatePipe, ManagedBadgeComponent],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.modules.title' | t }}</h1></div>
      </header>
      <p class="muted">{{ 'admin.modules.intro' | t }}</p>
      @if (error()) {
        <p-message severity="error" [text]="error()!" [closable]="true" (onClose)="error.set(null)" />
      }
      @if (loading()) {
        <p class="muted">{{ 'common.loading' | t }}</p>
      }
      <ul class="modules" role="list">
        @for (m of modules(); track m.id) {
          <li class="panel module" [attr.data-module]="m.id">
            <div class="row">
              <h2 class="grow">
                {{ m.name }} <span class="mono muted small">{{ m.id }} {{ m.version }}</span>
                <app-managed-badge kind="modules" [key]="m.id" />
              </h2>
              <p-tag
                [severity]="m.enabled ? 'success' : 'secondary'"
                [value]="(m.enabled ? 'common.enabled' : 'common.disabled') | t"
              />
            </div>
            @if (m.description) {
              <p class="small">{{ m.description }}</p>
            }
            <dl class="kv small">
              <dt>{{ 'admin.modules.dependsOn' | t }}</dt>
              <dd>{{ m.depends_on.length ? m.depends_on.join(', ') : ('common.none' | t) }}</dd>
              @if (m.dependants.length) {
                <dt>{{ 'admin.modules.dependants' | t }}</dt>
                <dd>{{ m.dependants.join(', ') }}</dd>
              }
              @if (m.missing.length) {
                <dt>{{ 'admin.modules.missing' | t }}</dt>
                <dd class="error-text">{{ m.missing.join(', ') }}</dd>
              }
            </dl>
            <div class="form-actions">
              @if (m.enabled) {
                <p-button
                  icon="pi pi-power-off"
                  [label]="'admin.modules.disable' | t"
                  severity="danger"
                  [outlined]="true"
                  [disabled]="m.dependants.length > 0 || busy() !== null"
                  [loading]="busy() === m.id"
                  [ariaLabel]="'admin.modules.disableNamed' | t: { name: m.name }"
                  (onClick)="disable(m)"
                />
              } @else {
                <p-button
                  icon="pi pi-check"
                  [label]="'admin.modules.enable' | t"
                  [disabled]="m.missing.length > 0 || busy() !== null"
                  [loading]="busy() === m.id"
                  [ariaLabel]="'admin.modules.enableNamed' | t: { name: m.name }"
                  (onClick)="setEnabled(m, true)"
                />
              }
            </div>
            @if (m.enabled && m.dependants.length) {
              <p class="muted small">{{ 'admin.modules.blockedByDependants' | t }}</p>
            }
            @if (!m.enabled && m.missing.length) {
              <p class="muted small">{{ 'admin.modules.blockedByMissing' | t }}</p>
            }
          </li>
        }
      </ul>
    </section>
  `,
  styles: `
    .modules {
      list-style: none;
      margin: 0;
      padding: 0;
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(22rem, 1fr));
      gap: 1rem;
    }
    .module {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
    }
    .module h2 {
      font-size: 1.05rem;
    }
  `,
})
export class ModulesPage implements OnInit {
  private readonly admin = inject(AdminApi);
  private readonly session = inject(Session);
  private readonly catalog = inject(Catalog);
  private readonly i18n = inject(I18n);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly config = inject(ConfigStatusService);

  protected readonly modules = signal<ModuleAdmin[]>([]);
  protected readonly loading = signal(true);
  protected readonly busy = signal<string | null>(null);
  protected readonly error = signal<string | null>(null);

  ngOnInit(): void {
    void this.config.load();
    void this.load();
  }

  private async load(): Promise<void> {
    try {
      const res = await this.admin.modules();
      this.modules.set(res.items.sort((a, b) => a.name.localeCompare(b.name)));
    } catch {
      this.modules.set([]);
    } finally {
      this.loading.set(false);
    }
  }

  protected disable(m: ModuleAdmin): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.config.isManaged('modules', m.id)
        ? `${this.i18n.t('admin.modules.disableConfirm', { name: m.name })} ${this.i18n.t('configAsCode.message')}`
        : this.i18n.t('admin.modules.disableConfirm', { name: m.name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('admin.modules.disable'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: () => void this.setEnabled(m, false),
    });
  }

  protected async setEnabled(m: ModuleAdmin, enabled: boolean): Promise<void> {
    this.busy.set(m.id);
    this.error.set(null);
    try {
      await this.admin.setModuleEnabled(m.id, enabled, { silent: true });
      this.toast.add({
        severity: 'success',
        summary: this.i18n.t(enabled ? 'admin.modules.enabledToast' : 'admin.modules.disabledToast', { name: m.name }),
        life: 3000,
      });
      await Promise.all([
        this.load(),
        this.session.refresh().catch(() => undefined),
        this.catalog.loadTypes(true).catch(() => undefined),
        this.catalog.loadRelationTypes(true).catch(() => undefined),
      ]);
    } catch (err) {
      const p = problemOf(err);
      const missing = Array.isArray(p?.['missing']) ? (p['missing'] as string[]) : [];
      const dependants = Array.isArray(p?.['dependants']) ? (p['dependants'] as string[]) : [];
      const parts = [problemMessage(p) || p?.title || this.i18n.t('errors.generic')];
      if (missing.length) parts.push(this.i18n.t('admin.modules.missingList', { list: missing.join(', ') }));
      if (dependants.length) parts.push(this.i18n.t('admin.modules.dependantsList', { list: dependants.join(', ') }));
      this.error.set(parts.join(' '));
      await this.load();
    } finally {
      this.busy.set(null);
    }
  }
}
