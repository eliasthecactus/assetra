import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { AdminApi } from '../../api/admin.api';
import { AuthSourceAdmin, AuthSourceTest } from '../../api/models';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { ManagedBadgeComponent, ManagedWarningComponent } from '../../ui/config/managed-badge.component';
import { AuthSourceFormComponent } from './auth-source-form.component';

/** OIDC auth sources: list, create, edit, test and delete. */
@Component({
  selector: 'app-admin-auth-sources-page',
  imports: [
    ButtonModule,
    MessageModule,
    TableModule,
    TagModule,
    TranslatePipe,
    AuthSourceFormComponent,
    ManagedBadgeComponent,
    ManagedWarningComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.authSources.title' | t }}</h1></div>
        <div class="actions">
          @if (!editing()) {
            <p-button
              icon="pi pi-plus"
              [label]="'admin.authSources.new' | t"
              (onClick)="editing.set('new')"
              data-testid="auth-source-new"
            />
          }
        </div>
      </header>
      <p class="muted">{{ 'admin.authSources.intro' | t }}</p>

      @if (editing(); as e) {
        <div class="panel">
          <h2 class="panel-title">
            {{ e === 'new' ? ('admin.authSources.new' | t) : ('admin.authSources.editTitle' | t: { name: e.name }) }}
            @if (e !== 'new') {
              <app-managed-badge kind="auth_sources" [key]="e.id" />
            }
          </h2>
          @if (e !== 'new') {
            <app-managed-warning kind="auth_sources" [key]="e.id" />
          }
          <app-auth-source-form [source]="editSource()" (saved)="onSaved($event)" (cancelled)="editing.set(null)" />
        </div>
      }

      @if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      }
      <p-table [value]="sources()" [loading]="loading()" styleClass="dense" dataKey="id">
        <ng-template #header>
          <tr>
            <th scope="col">{{ 'common.name' | t }}</th>
            <th scope="col">{{ 'admin.authSources.id' | t }}</th>
            <th scope="col">{{ 'admin.authSources.preset' | t }}</th>
            <th scope="col">{{ 'admin.authSources.issuer' | t }}</th>
            <th scope="col">{{ 'common.status' | t }}</th>
            <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
          </tr>
        </ng-template>
        <ng-template #body let-s>
          <tr>
            <td>
              {{ s.name }}
              <app-managed-badge kind="auth_sources" [key]="s.id" />
            </td>
            <td class="mono">{{ s.id }}</td>
            <td>{{ 'admin.authSources.presets.' + s.preset | t }}</td>
            <td class="mono small">{{ s.issuer }}</td>
            <td>
              <p-tag
                [severity]="s.enabled ? 'success' : 'secondary'"
                [value]="(s.enabled ? 'common.enabled' : 'common.disabled') | t"
              />
              @if (tests()[s.id]; as r) {
                <p-tag
                  class="test-tag"
                  [severity]="r.ok ? 'success' : 'danger'"
                  [value]="(r.ok ? 'admin.authSources.testOkShort' : 'admin.authSources.testFailedShort') | t"
                  [attr.title]="r.ok ? r.issuer : r.error"
                />
              }
            </td>
            <td class="nowrap">
              <p-button
                icon="pi pi-bolt"
                [text]="true"
                size="small"
                [ariaLabel]="'admin.authSources.testNamed' | t: { name: s.name }"
                [loading]="testing() === s.id"
                (onClick)="test(s)"
              />
              <p-button
                icon="pi pi-pencil"
                [text]="true"
                size="small"
                [ariaLabel]="('common.edit' | t) + ' ' + s.name"
                (onClick)="editing.set(s)"
              />
              <p-button
                icon="pi pi-trash"
                [text]="true"
                size="small"
                severity="danger"
                [ariaLabel]="('common.delete' | t) + ' ' + s.name"
                (onClick)="remove(s)"
              />
            </td>
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr>
            <td colspan="6" class="empty">{{ 'admin.authSources.empty' | t }}</td>
          </tr>
        </ng-template>
      </p-table>
    </section>
  `,
  styles: `
    .test-tag {
      margin-left: 0.35rem;
    }
    app-managed-warning:not(:empty) {
      display: block;
      margin-bottom: 0.75rem;
    }
  `,
})
export class AuthSourcesPage implements OnInit {
  private readonly admin = inject(AdminApi);
  private readonly i18n = inject(I18n);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly config = inject(ConfigStatusService);

  protected readonly sources = signal<AuthSourceAdmin[]>([]);
  protected readonly loading = signal(true);
  protected readonly loadError = signal<string | null>(null);
  protected readonly editing = signal<AuthSourceAdmin | 'new' | null>(null);
  protected readonly testing = signal<string | null>(null);
  protected readonly tests = signal<Record<string, AuthSourceTest>>({});
  protected readonly editSource = computed(() => {
    const e = this.editing();
    return e === 'new' || e === null ? null : e;
  });

  ngOnInit(): void {
    void this.config.load();
    void this.load();
  }

  private async load(): Promise<void> {
    this.loading.set(true);
    try {
      this.sources.set((await this.admin.authSources()).items);
      this.loadError.set(null);
    } catch (err) {
      this.loadError.set(problemMessage(problemOf(err)) || this.i18n.t('errors.loadFailed'));
    } finally {
      this.loading.set(false);
    }
  }

  protected onSaved(source: AuthSourceAdmin): void {
    const wasNew = this.editing() === 'new';
    this.sources.update((list) =>
      wasNew ? [...list, source] : list.map((s) => (s.id === source.id ? source : s)),
    );
    this.editing.set(wasNew ? source : null);
  }

  protected async test(source: AuthSourceAdmin): Promise<void> {
    this.testing.set(source.id);
    try {
      const result = await this.admin.testAuthSource(source.id, { silent: true });
      this.tests.update((t) => ({ ...t, [source.id]: result }));
    } catch (err) {
      const error = problemMessage(problemOf(err)) || this.i18n.t('errors.generic');
      this.tests.update((t) => ({ ...t, [source.id]: { ok: false, error } }));
    } finally {
      this.testing.set(null);
    }
  }

  protected remove(source: AuthSourceAdmin): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: `${this.i18n.t('common.deleteConfirm', { name: source.name })} ${this.i18n.t('admin.authSources.deleteHint')}`,
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.admin.deleteAuthSource(source.id);
          this.sources.update((list) => list.filter((s) => s.id !== source.id));
          if (this.editSource()?.id === source.id) this.editing.set(null);
          this.toast.add({ severity: 'success', summary: this.i18n.t('common.deleted'), life: 3000 });
        } catch {
          // The global error handler already shows the problem.
        }
      },
    });
  }
}
