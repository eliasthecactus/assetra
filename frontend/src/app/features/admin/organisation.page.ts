import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { AdminApi } from '../../api/admin.api';
import { DirectoryApi } from '../../api/directory.api';
import { OrgUnit, TagInfo } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { ManagedBadgeComponent, ManagedWarningComponent } from '../../ui/config/managed-badge.component';

export interface OrgRow {
  unit: OrgUnit;
  depth: number;
}

/** Org units ordered as a tree (parents before children, siblings by name) with their depth. */
export function orgTree(units: OrgUnit[]): OrgRow[] {
  const ids = new Set(units.map((u) => u.id));
  const out: OrgRow[] = [];
  const seen = new Set<string>();
  const visit = (parent: string | null, depth: number) => {
    units
      .filter((u) => (parent === null ? !u.parent_id || !ids.has(u.parent_id) : u.parent_id === parent))
      .sort((a, b) => a.name.localeCompare(b.name))
      .forEach((u) => {
        if (seen.has(u.id)) return;
        seen.add(u.id);
        out.push({ unit: u, depth });
        visit(u.id, depth + 1);
      });
  };
  visit(null, 0);
  return out;
}

/**
 * Path of an org unit as `assetra.yaml` identifies it: the names from the root down, joined with "/"
 * (`IT/Infrastructure`). Cycles and missing parents end the walk.
 */
export function orgUnitPath(unit: OrgUnit, units: readonly OrgUnit[]): string {
  const byId = new Map(units.map((u) => [u.id, u]));
  const names: string[] = [];
  const seen = new Set<string>();
  for (let u: OrgUnit | undefined = unit; u && !seen.has(u.id); u = u.parent_id ? byId.get(u.parent_id) : undefined) {
    seen.add(u.id);
    names.unshift(u.name.split(/\s+/).filter(Boolean).join(' '));
  }
  return names.join('/');
}

const KINDS = ['department', 'site', 'cost_centre', 'team'];

interface UnitDraft {
  id: string | null;
  name: string;
  kind: string;
  parent_id: string | null;
}

interface TagDraft {
  id: string | null;
  name: string;
  colour: string;
  scope: string | null;
}

/** Org units (tree) and tags. */
@Component({
  selector: 'app-admin-organisation-page',
  imports: [
    FormsModule,
    ButtonModule,
    InputTextModule,
    SelectModule,
    TableModule,
    TranslatePipe,
    ManagedBadgeComponent,
    ManagedWarningComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.org.title' | t }}</h1></div>
      </header>

      <div class="panel stack">
        <h2 class="panel-title">{{ 'admin.org.orgUnits' | t }}</h2>
        @if (editedUnit(); as eu) {
          <app-managed-warning kind="org_units" [key]="unitPath(eu)" />
        }
        <form class="form-grid" (ngSubmit)="saveUnit()" [attr.aria-label]="(unit.id ? 'admin.org.editUnit' : 'admin.org.newUnit') | t">
          <div class="field">
            <label for="ou-name" class="required">{{ 'common.name' | t }}</label>
            <input id="ou-name" name="name" pInputText [(ngModel)]="unit.name" required maxlength="200" [fluid]="true" />
          </div>
          <div class="field">
            <label for="ou-kind">{{ 'admin.org.kind' | t }}</label>
            <p-select
              inputId="ou-kind"
              name="kind"
              [options]="kindOptions()"
              optionLabel="label"
              optionValue="value"
              [editable]="true"
              [(ngModel)]="unit.kind"
              appendTo="body"
              [fluid]="true"
            />
          </div>
          <div class="field">
            <label for="ou-parent">{{ 'admin.org.parent' | t }}</label>
            <p-select
              inputId="ou-parent"
              name="parent"
              [options]="parentOptions()"
              optionLabel="label"
              optionValue="value"
              [(ngModel)]="unit.parent_id"
              [showClear]="true"
              [filter]="true"
              [placeholder]="'common.none' | t"
              appendTo="body"
              [fluid]="true"
            />
          </div>
          <div class="form-actions field">
            @if (unit.id) {
              <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="resetUnit()" />
            }
            <p-button
              type="submit"
              [icon]="unit.id ? 'pi pi-check' : 'pi pi-plus'"
              [label]="(unit.id ? 'common.save' : 'common.add') | t"
              [disabled]="!unit.name.trim()"
              [loading]="busy()"
            />
          </div>
        </form>
        <p-table [value]="tree()" styleClass="dense" dataKey="unit.id">
          <ng-template #header>
            <tr>
              <th scope="col">{{ 'common.name' | t }}</th>
              <th scope="col">{{ 'admin.org.kind' | t }}</th>
              <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
            </tr>
          </ng-template>
          <ng-template #body let-row>
            <tr>
              <td>
                <span class="indent" [style.padding-left.rem]="row.depth * 1.25">
                  @if (row.depth) {
                    <i class="pi pi-angle-right muted" aria-hidden="true"></i>
                  }
                  {{ row.unit.name }}
                  <app-managed-badge kind="org_units" [key]="unitPath(row.unit)" />
                </span>
              </td>
              <td>{{ kindLabel(row.unit.kind) }}</td>
              <td class="nowrap">
                <p-button
                  icon="pi pi-pencil"
                  [text]="true"
                  size="small"
                  [ariaLabel]="('common.edit' | t) + ' ' + row.unit.name"
                  (onClick)="editUnit(row.unit)"
                />
                <p-button
                  icon="pi pi-trash"
                  [text]="true"
                  size="small"
                  severity="danger"
                  [ariaLabel]="('common.delete' | t) + ' ' + row.unit.name"
                  (onClick)="deleteUnit(row.unit)"
                />
              </td>
            </tr>
          </ng-template>
          <ng-template #emptymessage>
            <tr><td colspan="3" class="empty">{{ 'admin.org.noUnits' | t }}</td></tr>
          </ng-template>
        </p-table>
      </div>

      <div class="panel stack">
        <h2 class="panel-title">{{ 'admin.org.tags' | t }}</h2>
        @if (editedTag(); as et) {
          <app-managed-warning kind="tags" [key]="et.name" />
        }
        <form class="form-grid" (ngSubmit)="saveTag()" [attr.aria-label]="(tag.id ? 'admin.org.editTag' : 'admin.org.newTag') | t">
          <div class="field">
            <label for="tag-name" class="required">{{ 'common.name' | t }}</label>
            <input id="tag-name" name="name" pInputText [(ngModel)]="tag.name" required maxlength="100" [fluid]="true" />
          </div>
          <div class="field">
            <label for="tag-colour">{{ 'admin.org.colour' | t }}</label>
            <input id="tag-colour" name="colour" type="color" class="colour" [(ngModel)]="tag.colour" />
          </div>
          <div class="field">
            <label for="tag-scope">{{ 'admin.org.tagScope' | t }}</label>
            <p-select
              inputId="tag-scope"
              name="scope"
              data-testid="tag-scope"
              [options]="scopeOptions()"
              optionLabel="label"
              optionValue="value"
              [(ngModel)]="tag.scope"
              [showClear]="true"
              [filter]="true"
              [placeholder]="'admin.org.tagScopeAny' | t"
              appendTo="body"
              [fluid]="true"
            />
            <span class="help" id="tag-scope-help">{{ 'admin.org.tagScopeHelp' | t }}</span>
          </div>
          <div class="form-actions field">
            @if (tag.id) {
              <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="resetTag()" />
            }
            <p-button
              type="submit"
              [icon]="tag.id ? 'pi pi-check' : 'pi pi-plus'"
              [label]="(tag.id ? 'common.save' : 'common.add') | t"
              [disabled]="!tag.name.trim()"
              [loading]="busy()"
            />
          </div>
        </form>
        <p-table [value]="tags()" styleClass="dense" dataKey="id">
          <ng-template #header>
            <tr>
              <th scope="col">{{ 'common.name' | t }}</th>
              <th scope="col">{{ 'admin.org.tagScope' | t }}</th>
              <th scope="col">{{ 'admin.org.usage' | t }}</th>
              <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
            </tr>
          </ng-template>
          <ng-template #body let-tg>
            <tr>
              <td>
                <span class="tag-dot" [style.background]="tg.colour" aria-hidden="true"></span>{{ tg.name }}
                <app-managed-badge kind="tags" [key]="tg.name" />
              </td>
              <td>{{ tg.scope ? scopeLabel(tg.scope) : ('admin.org.tagScopeAny' | t) }}</td>
              <td>{{ tg.usage }}</td>
              <td class="nowrap">
                <p-button
                  icon="pi pi-pencil"
                  [text]="true"
                  size="small"
                  [ariaLabel]="('common.edit' | t) + ' ' + tg.name"
                  (onClick)="editTag(tg)"
                />
                <p-button
                  icon="pi pi-trash"
                  [text]="true"
                  size="small"
                  severity="danger"
                  [ariaLabel]="('common.delete' | t) + ' ' + tg.name"
                  (onClick)="deleteTag(tg)"
                />
              </td>
            </tr>
          </ng-template>
          <ng-template #emptymessage>
            <tr><td colspan="4" class="empty">{{ 'admin.org.noTags' | t }}</td></tr>
          </ng-template>
        </p-table>
      </div>
    </section>
  `,
  styles: `
    .indent {
      display: inline-flex;
      align-items: center;
      gap: 0.3rem;
    }
    .colour {
      width: 3rem;
      height: 2.2rem;
      padding: 0.1rem;
      border: 1px solid var(--p-form-field-border-color);
      border-radius: var(--app-radius);
      background: transparent;
    }
    .form-actions.field {
      flex-direction: row;
      align-self: end;
    }
  `,
})
export class OrganisationPage implements OnInit {
  private readonly directory = inject(DirectoryApi);
  private readonly admin = inject(AdminApi);
  private readonly catalog = inject(Catalog);
  private readonly i18n = inject(I18n);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly config = inject(ConfigStatusService);

  protected readonly units = signal<OrgUnit[]>([]);
  protected readonly tags = signal<TagInfo[]>([]);
  protected readonly busy = signal(false);
  protected unit: UnitDraft = this.emptyUnit();
  protected tag: TagDraft = this.emptyTag();
  private readonly editingUnit = signal<string | null>(null);
  private readonly editingTag = signal<string | null>(null);
  /** The org unit / tag being edited, as stored (the draft name may already differ). */
  protected readonly editedUnit = computed(() => this.units().find((u) => u.id === this.editingUnit()) ?? null);
  protected readonly editedTag = computed(() => this.tags().find((t) => t.id === this.editingTag()) ?? null);

  protected readonly tree = computed(() => orgTree(this.units()));

  protected readonly kindOptions = computed(() => {
    this.i18n.lang();
    return KINDS.map((value) => ({ value, label: this.i18n.t(`admin.org.kinds.${value}`) }));
  });

  /** Possible parents: every unit except the edited one and its descendants. */
  protected readonly parentOptions = computed(() => {
    const editing = this.editingUnit();
    const excluded = new Set<string>();
    if (editing) {
      const collect = (id: string) => {
        excluded.add(id);
        for (const u of this.units()) if (u.parent_id === id && !excluded.has(u.id)) collect(u.id);
      };
      collect(editing);
    }
    return this.tree()
      .filter((r) => !excluded.has(r.unit.id))
      .map((r) => ({ value: r.unit.id, label: `${'  '.repeat(r.depth)}${r.unit.name}` }));
  });

  /**
   * Tag scope choices: an asset type restricts the tag to that type and its subtypes. A scope that
   * is no longer in the catalog (type of a disabled module) stays selectable by its key.
   */
  protected readonly scopeOptions = computed(() => {
    const options = this.catalog
      .types()
      .map((t) => ({ value: t.key, label: `${t.name} (${t.key})` }))
      .sort((a, b) => a.label.localeCompare(b.label));
    const current = this.editingScope();
    if (current && !options.some((o) => o.value === current)) options.unshift({ value: current, label: current });
    return options;
  });
  private readonly editingScope = signal<string | null>(null);

  ngOnInit(): void {
    void this.config.load();
    void this.loadUnits();
    void this.loadTags();
    void this.catalog.loadTypes().catch(() => undefined);
  }

  protected unitPath(u: OrgUnit): string {
    return orgUnitPath(u, this.units());
  }

  protected scopeLabel(key: string): string {
    const t = this.catalog.type(key);
    return t ? `${t.name} (${key})` : key;
  }

  protected kindLabel(kind: string): string {
    return kind ? this.i18n.tOr(`admin.org.kinds.${kind}`, kind) : '';
  }

  private emptyUnit(): UnitDraft {
    return { id: null, name: '', kind: 'department', parent_id: null };
  }

  private emptyTag(): TagDraft {
    return { id: null, name: '', colour: '#6366f1', scope: null };
  }

  private async loadUnits(): Promise<void> {
    try {
      this.units.set((await this.directory.orgUnits()).items);
    } catch {
      this.units.set([]);
    }
    void this.catalog.loadOrgUnits(true).catch(() => undefined);
  }

  private async loadTags(): Promise<void> {
    try {
      this.tags.set((await this.directory.tags()).items.sort((a, b) => a.name.localeCompare(b.name)));
    } catch {
      this.tags.set([]);
    }
    void this.catalog.loadTags(true).catch(() => undefined);
  }

  protected resetUnit(): void {
    this.unit = this.emptyUnit();
    this.editingUnit.set(null);
  }

  protected editUnit(u: OrgUnit): void {
    this.unit = { id: u.id, name: u.name, kind: u.kind, parent_id: u.parent_id };
    this.editingUnit.set(u.id);
    document.getElementById('ou-name')?.focus();
  }

  protected async saveUnit(): Promise<void> {
    const name = this.unit.name.trim();
    if (!name) return;
    const body = { name, kind: (this.unit.kind ?? '').trim(), parent_id: this.unit.parent_id ?? null };
    this.busy.set(true);
    try {
      if (this.unit.id) await this.directory.updateOrgUnit(this.unit.id, body);
      else await this.directory.createOrgUnit(body);
      this.resetUnit();
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
      await this.loadUnits();
    } catch {
      // Shown by the global error handler.
    } finally {
      this.busy.set(false);
    }
  }

  protected deleteUnit(u: OrgUnit): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: `${this.i18n.t('common.deleteConfirm', { name: u.name })} ${this.i18n.t('admin.org.deleteUnitHint')}`,
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.directory.deleteOrgUnit(u.id);
          if (this.unit.id === u.id) this.resetUnit();
          await this.loadUnits();
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }

  protected resetTag(): void {
    this.tag = this.emptyTag();
    this.editingScope.set(null);
    this.editingTag.set(null);
  }

  protected editTag(t: TagInfo): void {
    this.tag = { id: t.id, name: t.name, colour: t.colour || '#6366f1', scope: t.scope || null };
    this.editingScope.set(t.scope || null);
    this.editingTag.set(t.id);
    document.getElementById('tag-name')?.focus();
  }

  protected async saveTag(): Promise<void> {
    const name = this.tag.name.trim();
    if (!name) return;
    const body = { name, colour: this.tag.colour, scope: this.tag.scope || null };
    this.busy.set(true);
    try {
      if (this.tag.id) await this.admin.updateTag(this.tag.id, body);
      else await this.admin.createTag(body);
      this.resetTag();
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
      await this.loadTags();
    } catch {
      // Shown by the global error handler.
    } finally {
      this.busy.set(false);
    }
  }

  protected deleteTag(t: TagInfo): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: `${this.i18n.t('common.deleteConfirm', { name: t.name })} ${this.i18n.t('admin.org.deleteTagHint', { n: t.usage })}`,
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.admin.deleteTag(t.id);
          if (this.tag.id === t.id) this.resetTag();
          await this.loadTags();
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }
}
