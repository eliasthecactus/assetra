import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { TextareaModule } from 'primeng/textarea';
import { AdminApi } from '../../api/admin.api';
import { MetaApi } from '../../api/auth.api';
import { Permission, Role } from '../../api/models';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';
import { ManagedBadgeComponent, ManagedWarningComponent } from '../../ui/config/managed-badge.component';
import { isRoleKey } from './identifiers';
import { coveringWildcard, moduleWildcard, normalizePermissions, permissionModule } from './permissions';

interface RoleDraft {
  key: string;
  name: string;
  description: string;
  permissions: Set<string>;
}

/** Permissions sharing a module part (`isms`, `assets`, `admin`), grantable at once as `<module>.*`. */
interface PermissionSection {
  module: string;
  wildcard: string;
  items: Permission[];
}

/** Catalog group (`core` or a module id) with its sections. */
interface PermissionGroup {
  module: string;
  sections: PermissionSection[];
}

/** Roles: built-in roles are read-only; custom roles combine permissions freely. */
@Component({
  selector: 'app-admin-roles-page',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    MessageModule,
    TableModule,
    TagModule,
    TextareaModule,
    TranslatePipe,
    ManagedBadgeComponent,
    ManagedWarningComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.roles.title' | t }}</h1></div>
        <div class="actions">
          @if (!selected()) {
            <p-button icon="pi pi-plus" [label]="'admin.roles.new' | t" (onClick)="startNew()" />
          }
        </div>
      </header>

      @if (selected(); as sel) {
        <form class="panel stack" (ngSubmit)="save()" novalidate>
          <h2 class="panel-title">
            @if (readOnly()) {
              {{ 'admin.roles.viewTitle' | t: { name: sel.name } }}
            } @else if (sel.isNew) {
              {{ 'admin.roles.new' | t }}
            } @else {
              {{ 'admin.roles.editTitle' | t: { name: sel.name } }}
            }
            @if (!sel.isNew) {
              <app-managed-badge kind="roles" [key]="sel.key" />
            }
          </h2>
          @if (readOnly()) {
            <p-message severity="info" [text]="'admin.roles.builtinHint' | t" />
          }
          @if (!sel.isNew) {
            <app-managed-warning kind="roles" [key]="sel.key" />
          }
          <div class="form-grid">
            <div class="field">
              <label for="role-key" class="required">{{ 'common.key' | t }}</label>
              <input
                id="role-key"
                name="key"
                pInputText
                class="mono"
                [(ngModel)]="draft.key"
                [disabled]="!sel.isNew"
                required
                maxlength="63"
                autocomplete="off"
                spellcheck="false"
                [invalid]="!!errors()['key']"
                aria-describedby="role-key-help"
                [fluid]="true"
              />
              <span class="help" id="role-key-help">{{ errors()['key'] || ('admin.roles.keyHelp' | t) }}</span>
            </div>
            <div class="field">
              <label for="role-name" class="required">{{ 'common.name' | t }}</label>
              <input
                id="role-name"
                name="name"
                pInputText
                [(ngModel)]="draft.name"
                [disabled]="readOnly()"
                required
                [invalid]="!!errors()['name']"
                [fluid]="true"
              />
              @if (errors()['name']) {
                <span class="error-text">{{ errors()['name'] }}</span>
              }
            </div>
            <div class="field wide">
              <label for="role-desc">{{ 'common.description' | t }}</label>
              <textarea
                id="role-desc"
                name="description"
                pTextarea
                rows="2"
                [(ngModel)]="draft.description"
                [disabled]="readOnly()"
                [fluid]="true"
              ></textarea>
            </div>
          </div>

          <fieldset class="group">
            <legend>{{ 'admin.roles.permissions' | t }} ({{ draft.permissions.size }})</legend>
            @if (errors()['permissions']) {
              <p class="error-text">{{ errors()['permissions'] }}</p>
            }
            <div class="perm-groups">
              @for (g of groups(); track g.module) {
                <div class="perm-group" role="group" [attr.aria-labelledby]="'perm-mod-' + g.module">
                  <h3 class="small" [id]="'perm-mod-' + g.module">{{ g.module }}</h3>
                  @for (s of g.sections; track s.wildcard) {
                    <div class="perm-section" [attr.data-module]="s.module">
                      <div class="field-check perm wildcard">
                        <p-checkbox
                          [inputId]="'perm-' + s.wildcard"
                          [binary]="true"
                          [ngModel]="draft.permissions.has(s.wildcard)"
                          (ngModelChange)="toggle(s.wildcard, $event)"
                          [ngModelOptions]="{ standalone: true }"
                          [disabled]="readOnly()"
                        />
                        <label [for]="'perm-' + s.wildcard">
                          <span class="mono">{{ s.wildcard }}</span>
                          <span class="muted small"> {{ 'admin.roles.wildcard' | t: { module: s.module } }}</span>
                        </label>
                      </div>
                      @for (p of s.items; track p.key) {
                        @let cover = coveredBy(p.key);
                        <div class="field-check perm item" [class.covered]="!!cover" [attr.data-covered-by]="cover">
                          <p-checkbox
                            [inputId]="'perm-' + p.key"
                            [binary]="true"
                            [ngModel]="!!cover || draft.permissions.has(p.key)"
                            (ngModelChange)="toggle(p.key, $event)"
                            [ngModelOptions]="{ standalone: true }"
                            [disabled]="readOnly() || !!cover"
                          />
                          <label [for]="'perm-' + p.key">
                            <span class="mono">{{ p.key }}</span>
                            <span class="muted small"> {{ p.description }}</span>
                            @if (cover) {
                              <span class="covered-hint small"> ({{ 'admin.roles.coveredBy' | t: { wildcard: cover } }})</span>
                            }
                          </label>
                        </div>
                      }
                    </div>
                  }
                </div>
              }
            </div>
            @if (extraPermissions().length) {
              <p class="small">
                {{ 'admin.roles.otherPermissions' | t }}
                @for (p of extraPermissions(); track p) {
                  <code class="mono">{{ p }}</code>&nbsp;
                }
              </p>
            }
          </fieldset>

          @if (error()) {
            <p-message severity="error" [text]="error()!" />
          }
          <div class="form-actions">
            @if (readOnly()) {
              <p-button type="button" icon="pi pi-copy" [label]="'admin.roles.duplicate' | t" severity="secondary" (onClick)="duplicate()" />
              <p-button type="button" [label]="'common.close' | t" (onClick)="selected.set(null)" />
            } @else {
              <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="selected.set(null)" />
              <p-button type="submit" icon="pi pi-check" [label]="'common.save' | t" [loading]="busy()" />
            }
          </div>
        </form>
      }

      <p-table [value]="roles()" [loading]="loading()" styleClass="dense" dataKey="key">
        <ng-template #header>
          <tr>
            <th scope="col">{{ 'common.name' | t }}</th>
            <th scope="col">{{ 'common.key' | t }}</th>
            <th scope="col">{{ 'common.description' | t }}</th>
            <th scope="col">{{ 'admin.roles.permissions' | t }}</th>
            <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
          </tr>
        </ng-template>
        <ng-template #body let-r>
          <tr>
            <td>
              {{ r.name }}
              @if (r.builtin) {
                <p-tag severity="secondary" [value]="'admin.roles.builtin' | t" />
              }
              <app-managed-badge kind="roles" [key]="r.key" />
            </td>
            <td class="mono">{{ r.key }}</td>
            <td class="small">{{ r.description }}</td>
            <td>{{ r.permissions.length }}</td>
            <td class="nowrap">
              <p-button
                [icon]="r.builtin ? 'pi pi-eye' : 'pi pi-pencil'"
                [text]="true"
                size="small"
                [ariaLabel]="((r.builtin ? 'admin.roles.view' : 'common.edit') | t) + ' ' + r.name"
                (onClick)="open(r)"
              />
              @if (!r.builtin) {
                <p-button
                  icon="pi pi-trash"
                  [text]="true"
                  size="small"
                  severity="danger"
                  [ariaLabel]="('common.delete' | t) + ' ' + r.name"
                  (onClick)="remove(r)"
                />
              }
            </td>
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr><td colspan="5" class="empty">{{ 'admin.roles.empty' | t }}</td></tr>
        </ng-template>
      </p-table>
    </section>
  `,
  styles: `
    .perm-groups {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(19rem, 1fr));
      gap: 0.75rem 1.25rem;
    }
    .perm-group h3 {
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--p-text-muted-color);
      margin-bottom: 0.35rem;
    }
    .perm {
      align-items: flex-start;
      margin-bottom: 0.3rem;
    }
    .perm-section + .perm-section {
      margin-top: 0.5rem;
    }
    .perm.item {
      margin-left: 1.25rem;
    }
    .perm.covered label {
      opacity: 0.75;
    }
    .covered-hint {
      color: var(--p-primary-color);
    }
  `,
})
export class RolesPage implements OnInit {
  private readonly admin = inject(AdminApi);
  private readonly meta = inject(MetaApi);
  private readonly i18n = inject(I18n);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly config = inject(ConfigStatusService);

  protected readonly roles = signal<Role[]>([]);
  protected readonly permissions = signal<Permission[]>([]);
  protected readonly loading = signal(true);
  protected readonly selected = signal<(Role & { isNew: boolean }) | null>(null);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly errors = signal<Record<string, string>>({});
  protected draft: RoleDraft = { key: '', name: '', description: '', permissions: new Set() };
  private readonly draftVersion = signal(0);

  protected readonly readOnly = computed(() => !!this.selected()?.builtin && !this.selected()?.isNew);

  /**
   * Catalog groups (core first), each split into sections by module part so that every module of the
   * catalog can be granted as a whole (`isms.*`, and `assets.*`, `admin.*`, ... within core).
   */
  protected readonly groups = computed<PermissionGroup[]>(() => {
    const map = new Map<string, Map<string, Permission[]>>();
    for (const p of this.permissions()) {
      const group = p.module || 'core';
      const module = permissionModule(p.key);
      if (!map.has(group)) map.set(group, new Map());
      const sections = map.get(group)!;
      if (!sections.has(module)) sections.set(module, []);
      sections.get(module)!.push(p);
    }
    return [...map.entries()]
      .sort(([a], [b]) => (a === 'core' ? -1 : b === 'core' ? 1 : a.localeCompare(b)))
      .map(([module, sections]) => ({
        module,
        sections: [...sections.entries()]
          .sort(([a], [b]) => (a === module ? -1 : b === module ? 1 : a.localeCompare(b)))
          .map(([m, items]) => ({
            module: m,
            wildcard: moduleWildcard(m),
            items: items.sort((a, b) => a.key.localeCompare(b.key)),
          })),
      }));
  });

  /** Permissions on the role without a checkbox (`*`, permissions and wildcards of disabled modules). */
  protected readonly extraPermissions = computed(() => {
    this.draftVersion();
    this.selected();
    const known = new Set(this.permissions().map((p) => p.key));
    for (const g of this.groups()) for (const s of g.sections) known.add(s.wildcard);
    return [...this.draft.permissions].filter((p) => !known.has(p)).sort();
  });

  async ngOnInit(): Promise<void> {
    void this.config.load();
    try {
      const [roles, perms] = await Promise.all([this.admin.roles(), this.meta.permissions()]);
      this.roles.set(roles.items);
      this.permissions.set(perms.items);
    } finally {
      this.loading.set(false);
    }
  }

  protected startNew(): void {
    this.setDraft({ key: '', name: '', description: '', permissions: [], builtin: false }, true);
  }

  protected open(role: Role): void {
    this.setDraft(role, false);
  }

  protected duplicate(): void {
    const sel = this.selected();
    if (!sel) return;
    this.setDraft(
      {
        key: `${sel.key}_custom`.slice(0, 63),
        name: this.i18n.t('admin.roles.copyOf', { name: sel.name }),
        description: sel.description,
        permissions: sel.permissions,
        builtin: false,
      },
      true,
    );
  }

  private setDraft(role: Role, isNew: boolean): void {
    this.draft = {
      key: role.key,
      name: role.name,
      description: role.description,
      permissions: new Set(role.permissions),
    };
    this.errors.set({});
    this.error.set(null);
    this.selected.set({ ...role, isNew });
    this.draftVersion.update((v) => v + 1);
  }

  /** The granted module wildcard that covers `key` (shown checked and locked), or null. */
  protected coveredBy(key: string): string | null {
    return coveringWildcard(key, this.draft.permissions);
  }

  protected toggle(key: string, on: boolean): void {
    if (on) this.draft.permissions.add(key);
    else this.draft.permissions.delete(key);
    this.draftVersion.update((v) => v + 1);
  }

  protected async save(): Promise<void> {
    const sel = this.selected();
    if (!sel || this.readOnly()) return;
    const errs: Record<string, string> = {};
    if (sel.isNew && !isRoleKey(this.draft.key)) errs['key'] = this.i18n.t('admin.roles.keyInvalid');
    if (!this.draft.name.trim()) errs['name'] = this.i18n.t('validation.required');
    if (!this.draft.permissions.size) errs['permissions'] = this.i18n.t('admin.roles.permissionsRequired');
    this.errors.set(errs);
    if (Object.keys(errs).length) return;
    const body = {
      name: this.draft.name.trim(),
      description: this.draft.description.trim(),
      // Individual permissions a granted wildcard covers are redundant: keep the role minimal.
      permissions: normalizePermissions(this.draft.permissions),
    };
    this.busy.set(true);
    this.error.set(null);
    try {
      const saved = sel.isNew
        ? await this.admin.createRole({ key: this.draft.key, ...body }, { silent: true })
        : await this.admin.updateRole(sel.key, body, { silent: true });
      this.roles.update((list) =>
        sel.isNew ? [...list, saved] : list.map((r) => (r.key === saved.key ? saved : r)),
      );
      this.selected.set(null);
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
    } catch (err) {
      const problem = problemOf(err);
      this.errors.set(fieldErrors(problem));
      this.error.set(problemMessage(problem) || problem?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected remove(role: Role): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: `${this.i18n.t('common.deleteConfirm', { name: role.name })} ${this.i18n.t('admin.roles.deleteHint')}`,
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.admin.deleteRole(role.key);
          this.roles.update((list) => list.filter((r) => r.key !== role.key));
          if (this.selected()?.key === role.key) this.selected.set(null);
          this.toast.add({ severity: 'success', summary: this.i18n.t('common.deleted'), life: 3000 });
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }
}
