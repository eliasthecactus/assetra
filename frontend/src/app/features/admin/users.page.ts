import { Component, computed, effect, inject, OnInit, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { AdminApi } from '../../api/admin.api';
import { PrincipalKind, Role, RoleAssignment, Scope, TotpEnrolment, UserAdmin } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { CopyButtonComponent } from '../../ui/copy/copy-button.component';
import { QrCodeComponent } from '../../ui/qr/qr-code.component';
import { describeScope, normalizeScope } from './scope';
import { ScopeEditorComponent } from './scope-editor.component';

const PAGE_SIZE = 50;

/** Users and groups: activation, break-glass flag, role assignments with scopes, MFA reset. */
@Component({
  selector: 'app-admin-users-page',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TableModule,
    TagModule,
    TranslatePipe,
    CopyButtonComponent,
    QrCodeComponent,
    ScopeEditorComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.users.title' | t }}</h1></div>
      </header>

      <form class="row" role="search" (ngSubmit)="applySearch()">
        <label for="users-q" class="sr-only">{{ 'common.search' | t }}</label>
        <input id="users-q" name="q" pInputText type="search" [(ngModel)]="qInput" [placeholder]="'admin.users.searchPlaceholder' | t" />
        <label for="users-kind" class="sr-only">{{ 'common.type' | t }}</label>
        <p-select
          inputId="users-kind"
          name="kind"
          [options]="kindOptions()"
          optionLabel="label"
          optionValue="value"
          [ngModel]="kind()"
          (ngModelChange)="setKind($event)"
          [showClear]="true"
          [placeholder]="'admin.users.allKinds' | t"
        />
        <p-button type="submit" icon="pi pi-search" [label]="'common.search' | t" severity="secondary" />
      </form>

      @if (selected(); as u) {
        <div class="panel stack" data-testid="user-detail">
          <div class="row">
            <h2 class="panel-title grow">{{ u.display_name }}</h2>
            <p-button icon="pi pi-times" [text]="true" [ariaLabel]="'common.close' | t" (onClick)="selected.set(null)" />
          </div>
          <dl class="kv">
            <dt>{{ 'admin.users.username' | t }}</dt>
            <dd class="mono">{{ u.username || '–' }}</dd>
            <dt>{{ 'admin.users.email' | t }}</dt>
            <dd>{{ u.email || '–' }}</dd>
            <dt>{{ 'admin.users.idp' | t }}</dt>
            <dd>{{ u.idp || '–' }}</dd>
            <dt>{{ 'admin.users.lastLogin' | t }}</dt>
            <dd>{{ u.last_login_at ? i18n.dateTime(u.last_login_at) : ('common.never' | t) }}</dd>
            <dt>{{ 'admin.users.mfa' | t }}</dt>
            <dd>{{ (u.totp_enabled ? 'admin.users.totpOn' : 'admin.users.totpOff') | t }}</dd>
          </dl>
          <div class="row">
            <div class="field-check">
              <p-checkbox
                inputId="user-active"
                [binary]="true"
                [ngModel]="u.is_active"
                (ngModelChange)="patchUser(u, { is_active: $event })"
                [disabled]="busy()"
              />
              <label for="user-active">{{ 'admin.users.active' | t }}</label>
            </div>
            @if (isLocal(u)) {
              <div class="field-check">
                <p-checkbox
                  inputId="user-breakglass"
                  [binary]="true"
                  [ngModel]="u.is_break_glass"
                  (ngModelChange)="patchUser(u, { is_break_glass: $event })"
                  [disabled]="busy()"
                />
                <label for="user-breakglass">{{ 'admin.users.breakGlass' | t }}</label>
              </div>
              <p-button
                icon="pi pi-refresh"
                [label]="'admin.users.resetMfa' | t"
                severity="warn"
                [outlined]="true"
                size="small"
                (onClick)="resetMfa(u)"
              />
            }
          </div>

          <h3>{{ 'admin.users.roleAssignments' | t }}</h3>
          <p-table [value]="assignments()" styleClass="dense" dataKey="id">
            <ng-template #header>
              <tr>
                <th scope="col">{{ 'admin.users.role' | t }}</th>
                <th scope="col">{{ 'admin.scope.title' | t }}</th>
                <th scope="col">{{ 'admin.users.source' | t }}</th>
                <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
              </tr>
            </ng-template>
            <ng-template #body let-a>
              <tr>
                <td>{{ a.role_name }} <span class="mono muted small">{{ a.role_key }}</span></td>
                <td class="small">{{ scopeText(a.scope) || ('admin.scope.unrestricted' | t) }}</td>
                <td><p-tag severity="secondary" [value]="a.source" /></td>
                <td>
                  <p-button
                    icon="pi pi-trash"
                    [text]="true"
                    size="small"
                    severity="danger"
                    [ariaLabel]="('common.remove' | t) + ' ' + a.role_name"
                    (onClick)="removeAssignment(u, a)"
                  />
                </td>
              </tr>
            </ng-template>
            <ng-template #emptymessage>
              <tr><td colspan="4" class="empty">{{ 'admin.users.noRoles' | t }}</td></tr>
            </ng-template>
          </p-table>

          <form class="stack" (ngSubmit)="assign(u)">
            <div class="row">
              <label for="assign-role">{{ 'admin.users.assignRole' | t }}</label>
              <p-select
                inputId="assign-role"
                name="role"
                [options]="roles()"
                optionLabel="name"
                optionValue="key"
                [(ngModel)]="newRole"
                [placeholder]="'common.select' | t"
                appendTo="body"
              />
              <div class="field-check">
                <p-checkbox inputId="assign-restrict" name="restrict" [binary]="true" [(ngModel)]="restrict" />
                <label for="assign-restrict">{{ 'admin.scope.restrict' | t }}</label>
              </div>
              <p-button type="submit" icon="pi pi-plus" [label]="'common.add' | t" [disabled]="!newRole" [loading]="busy()" />
            </div>
            @if (restrict) {
              <app-scope-editor [(value)]="newScope" idPrefix="assign-scope" />
            }
          </form>
        </div>
      }

      <p-table [value]="users()" [loading]="loading()" styleClass="dense" dataKey="id">
        <ng-template #header>
          <tr>
            <th scope="col">{{ 'common.name' | t }}</th>
            <th scope="col">{{ 'admin.users.username' | t }}</th>
            <th scope="col">{{ 'admin.users.email' | t }}</th>
            <th scope="col">{{ 'common.type' | t }}</th>
            <th scope="col">{{ 'admin.users.idp' | t }}</th>
            <th scope="col">{{ 'nav.roles' | t }}</th>
            <th scope="col">{{ 'common.status' | t }}</th>
            <th scope="col">{{ 'admin.users.lastLogin' | t }}</th>
            <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
          </tr>
        </ng-template>
        <ng-template #body let-u>
          <tr [class.inactive]="!u.is_active">
            <td>{{ u.display_name }}</td>
            <td class="mono">{{ u.username }}</td>
            <td>{{ u.email }}</td>
            <td>{{ 'principalKind.' + u.kind | t }}</td>
            <td>{{ u.idp }}</td>
            <td class="small">{{ roleNames(u) }}</td>
            <td class="nowrap">
              <p-tag
                [severity]="u.is_active ? 'success' : 'secondary'"
                [value]="(u.is_active ? 'admin.users.active' : 'admin.users.inactive') | t"
              />
              @if (u.is_break_glass) {
                <p-tag severity="warn" [value]="'admin.users.breakGlass' | t" />
              }
            </td>
            <td class="small nowrap">{{ u.last_login_at ? i18n.dateTime(u.last_login_at) : ('common.never' | t) }}</td>
            <td>
              <p-button
                icon="pi pi-sliders-h"
                [text]="true"
                size="small"
                [ariaLabel]="'admin.users.manage' | t: { name: u.display_name }"
                (onClick)="open(u)"
              />
            </td>
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr><td colspan="9" class="empty">{{ 'admin.users.empty' | t }}</td></tr>
        </ng-template>
      </p-table>
      <nav class="row" [attr.aria-label]="'admin.paging' | t">
        <span class="muted small">{{ 'admin.totalCount' | t: { n: total() } }}</span>
        <span class="spacer"></span>
        <p-button
          icon="pi pi-chevron-left"
          [label]="'common.previous' | t"
          severity="secondary"
          [text]="true"
          [disabled]="cursors().length === 0"
          (onClick)="prev()"
        />
        <p-button
          icon="pi pi-chevron-right"
          iconPos="right"
          [label]="'common.next' | t"
          severity="secondary"
          [text]="true"
          [disabled]="!nextCursor()"
          (onClick)="next()"
        />
      </nav>
    </section>

    <p-dialog
      [visible]="!!mfa()"
      (visibleChange)="!$event && mfa.set(null)"
      [modal]="true"
      [header]="'admin.users.mfaResetTitle' | t"
      [style]="{ width: 'min(28rem, 95vw)' }"
    >
      @if (mfa(); as m) {
        <div class="stack">
          <p-message severity="warn" [text]="'admin.users.mfaResetOnce' | t" />
          <app-qr-code [value]="m.otpauth_uri" [label]="'admin.users.qrLabel' | t" />
          <span class="label small">{{ 'admin.users.totpSecret' | t }}</span>
          <div class="secret-once">
            <code class="mono grow">{{ m.secret }}</code>
            <app-copy-button [value]="m.secret" />
          </div>
          <div class="form-actions">
            <p-button [label]="'common.close' | t" (onClick)="mfa.set(null)" />
          </div>
        </div>
      }
    </p-dialog>
  `,
  styles: `
    tr.inactive td {
      color: var(--p-text-muted-color);
    }
  `,
})
export class UsersPage implements OnInit {
  private readonly admin = inject(AdminApi);
  protected readonly i18n = inject(I18n);
  private readonly catalog = inject(Catalog);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);

  protected readonly users = signal<UserAdmin[]>([]);
  protected readonly roles = signal<Role[]>([]);
  protected readonly loading = signal(true);
  protected readonly busy = signal(false);
  protected readonly total = signal(0);
  protected readonly nextCursor = signal<string | null>(null);
  /** Cursors of the pages before the current one (`null` = first page). */
  protected readonly cursors = signal<(string | null)[]>([]);
  private currentCursor: string | null = null;
  protected readonly q = signal<string | null>(null);
  protected readonly kind = signal<PrincipalKind | null>(null);
  protected qInput = '';

  protected readonly selected = signal<UserAdmin | null>(null);
  protected readonly assignments = signal<RoleAssignment[]>([]);
  protected readonly mfa = signal<TotpEnrolment | null>(null);
  protected newRole: string | null = null;
  protected restrict = false;
  protected newScope: Scope | null = null;

  protected readonly kindOptions = computed(() => {
    this.i18n.lang();
    return (['user', 'group', 'service'] as PrincipalKind[]).map((value) => ({
      value,
      label: this.i18n.t(`principalKind.${value}`),
    }));
  });

  constructor() {
    const params = this.route.snapshot.queryParamMap;
    this.qInput = params.get('q') ?? '';
    this.q.set(params.get('q'));
    const kind = params.get('kind');
    if (kind === 'user' || kind === 'group' || kind === 'service') this.kind.set(kind);
    // Filters live in the URL (shareable); reload the first page when they change.
    effect(() => {
      const q = this.q();
      const kind = this.kind();
      untracked(() => {
        this.cursors.set([]);
        void this.load(null);
        void this.router.navigate([], {
          relativeTo: this.route,
          queryParams: { q: q || null, kind: kind || null },
          queryParamsHandling: 'merge',
          replaceUrl: true,
        });
      });
    });
  }

  ngOnInit(): void {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.catalog.loadOrgUnits().catch(() => undefined);
    void this.admin
      .roles()
      .then((r) => this.roles.set(r.items))
      .catch(() => undefined);
  }

  private async load(cursor: string | null): Promise<void> {
    this.loading.set(true);
    try {
      const page = await this.admin.users({ q: this.q(), kind: this.kind(), cursor, limit: PAGE_SIZE });
      this.users.set(page.items);
      this.total.set(page.total);
      this.nextCursor.set(page.next_cursor);
      this.currentCursor = cursor;
    } catch {
      this.users.set([]);
    } finally {
      this.loading.set(false);
    }
  }

  protected applySearch(): void {
    this.q.set(this.qInput.trim() || null);
  }

  protected setKind(kind: PrincipalKind | null): void {
    this.kind.set(kind ?? null);
  }

  protected next(): void {
    const n = this.nextCursor();
    if (!n) return;
    this.cursors.update((c) => [...c, this.currentCursor]);
    void this.load(n);
  }

  protected prev(): void {
    const stack = this.cursors();
    if (!stack.length) return;
    const previous = stack[stack.length - 1];
    this.cursors.set(stack.slice(0, -1));
    void this.load(previous);
  }

  protected isLocal(u: UserAdmin): boolean {
    return u.kind === 'user' && (u.idp === 'local' || (!u.idp && !!u.username));
  }

  protected roleNames(u: UserAdmin): string {
    return [...new Set(u.roles.map((r) => r.role_name))].join(', ');
  }

  protected scopeText(scope: Scope | null): string {
    return describeScope(scope, this.catalog, this.i18n);
  }

  protected async open(u: UserAdmin): Promise<void> {
    this.selected.set(u);
    this.assignments.set(u.roles);
    this.newRole = null;
    this.restrict = false;
    this.newScope = null;
    try {
      const res = await this.admin.userRoles(u.id);
      if (this.selected()?.id === u.id) this.assignments.set(res.items);
    } catch {
      // Keep the roles from the list response.
    }
  }

  private replaceUser(updated: UserAdmin): void {
    this.users.update((list) => list.map((x) => (x.id === updated.id ? updated : x)));
    if (this.selected()?.id === updated.id) this.selected.set(updated);
  }

  protected async patchUser(u: UserAdmin, body: { is_active?: boolean; is_break_glass?: boolean }): Promise<void> {
    this.busy.set(true);
    try {
      this.replaceUser(await this.admin.updateUser(u.id, body));
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
    } catch {
      // Revert the checkbox to the server state.
      this.selected.set({ ...u });
    } finally {
      this.busy.set(false);
    }
  }

  private async refreshAssignments(u: UserAdmin): Promise<void> {
    const res = await this.admin.userRoles(u.id);
    this.assignments.set(res.items);
    this.replaceUser({ ...u, roles: res.items });
  }

  protected async assign(u: UserAdmin): Promise<void> {
    if (!this.newRole) return;
    this.busy.set(true);
    try {
      await this.admin.assignRole(u.id, this.newRole, this.restrict ? normalizeScope(this.newScope) : null);
      await this.refreshAssignments(u);
      this.newRole = null;
      this.restrict = false;
      this.newScope = null;
      this.toast.add({ severity: 'success', summary: this.i18n.t('admin.users.roleAssigned'), life: 3000 });
    } catch {
      // Shown by the global error handler.
    } finally {
      this.busy.set(false);
    }
  }

  protected removeAssignment(u: UserAdmin, a: RoleAssignment): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.i18n.t('admin.users.removeRoleConfirm', { role: a.role_name, name: u.display_name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.remove'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.admin.removeAssignment(a.id);
          await this.refreshAssignments(u);
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }

  protected resetMfa(u: UserAdmin): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.i18n.t('admin.users.resetMfaConfirm', { name: u.display_name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('admin.users.resetMfa'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'warn' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          this.mfa.set(await this.admin.resetMfa(u.id));
          this.replaceUser({ ...u, totp_enabled: false });
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }
}
