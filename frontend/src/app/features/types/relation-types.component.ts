import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { CARDINALITIES, Cardinality, RelationType } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';
import { ManagedBadgeComponent, ManagedWarningComponent } from '../../ui/config/managed-badge.component';
import { KEY_PATTERN } from './type-model';

interface RelationDraft {
  key: string;
  name: string;
  inverse_name: string;
  from_types: string[];
  to_types: string[];
  cardinality: Cardinality;
  propagates_protection: boolean;
}

function emptyRelation(): RelationDraft {
  return {
    key: '',
    name: '',
    inverse_name: '',
    from_types: [],
    to_types: [],
    cardinality: 'many_to_many',
    propagates_protection: false,
  };
}

/** Relation types: all are listed, custom ones (`editable`) can be created, edited and deleted. */
@Component({
  selector: 'app-relation-types',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    MultiSelectModule,
    SelectModule,
    TableModule,
    TagModule,
    CanDirective,
    TranslatePipe,
    ManagedBadgeComponent,
    ManagedWarningComponent,
  ],
  templateUrl: './relation-types.component.html',
})
export class RelationTypesComponent implements OnInit {
  private readonly api = inject(TypesApi);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  private readonly session = inject(Session);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  protected readonly loading = signal(true);
  protected readonly canWrite = computed(() => this.session.has('types:write'));
  protected readonly items = computed(() =>
    [...this.catalog.relationTypes()].sort((a, b) => a.name.localeCompare(b.name)),
  );

  protected readonly editingKey = signal<string | null>(null);
  protected readonly dialogOpen = signal(false);
  protected readonly draft = signal<RelationDraft>(emptyRelation());
  protected readonly attempted = signal(false);
  protected readonly serverErrors = signal<Record<string, string>>({});
  protected readonly general = signal<string | null>(null);
  protected readonly busy = signal(false);

  protected readonly typeOptions = computed(() =>
    this.catalog
      .types()
      .map((t) => ({ value: t.key, label: `${t.name} (${t.key})` }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );
  protected readonly cardinalityOptions = computed(() => {
    this.i18n.lang();
    return CARDINALITIES.map((c) => ({ value: c, label: this.i18n.t(`types.cardinality.${c}`) }));
  });

  protected readonly problems = computed(() => {
    const d = this.draft();
    const out: Record<string, string> = {};
    if (this.editingKey() === null) {
      if (!KEY_PATTERN.test(d.key)) out['key'] = this.i18n.t('types.err.keyPattern');
      else if (this.catalog.relationTypes().some((r) => r.key === d.key)) out['key'] = this.i18n.t('types.err.keyTaken');
    }
    if (!d.name.trim()) out['name'] = this.i18n.t('validation.required');
    if (!d.inverse_name.trim()) out['inverse_name'] = this.i18n.t('validation.required');
    return out;
  });
  protected readonly shown = computed(() => ({
    ...(this.attempted() ? this.problems() : {}),
    ...this.serverErrors(),
  }));

  async ngOnInit(): Promise<void> {
    try {
      await Promise.all([this.catalog.loadRelationTypes(), this.catalog.loadTypes()]);
    } finally {
      this.loading.set(false);
    }
  }

  protected typeList(keys: string[]): string {
    return keys.length ? keys.map((k) => this.catalog.typeName(k)).join(', ') : this.i18n.t('types.anyType');
  }

  protected set<K extends keyof RelationDraft>(key: K, value: RelationDraft[K]): void {
    this.draft.update((d) => ({ ...d, [key]: value }));
  }

  protected openCreate(): void {
    this.open(null, emptyRelation());
  }

  protected openEdit(r: RelationType): void {
    this.open(r.key, {
      key: r.key,
      name: r.name,
      inverse_name: r.inverse_name,
      from_types: [...r.from_types],
      to_types: [...r.to_types],
      cardinality: r.cardinality,
      propagates_protection: r.propagates_protection,
    });
  }

  private open(key: string | null, draft: RelationDraft): void {
    this.editingKey.set(key);
    this.draft.set(draft);
    this.attempted.set(false);
    this.serverErrors.set({});
    this.general.set(null);
    this.dialogOpen.set(true);
  }

  protected async save(): Promise<void> {
    this.attempted.set(true);
    this.serverErrors.set({});
    this.general.set(null);
    if (Object.keys(this.problems()).length) return;
    const d = this.draft();
    const body = {
      name: d.name.trim(),
      inverse_name: d.inverse_name.trim(),
      from_types: d.from_types,
      to_types: d.to_types,
      cardinality: d.cardinality,
      propagates_protection: d.propagates_protection,
    };
    this.busy.set(true);
    try {
      const key = this.editingKey();
      const saved = key
        ? await this.api.updateRelationType(key, body, { silent: true })
        : await this.api.createRelationType({ key: d.key, ...body }, { silent: true });
      await this.catalog.loadRelationTypes(true);
      this.toast.add({ severity: 'success', summary: this.i18n.t('types.relationSaved', { name: saved.name }), life: 3000 });
      this.dialogOpen.set(false);
    } catch (err) {
      const p = problemOf(err);
      const errs = fieldErrors(p);
      const general = errs[''];
      delete errs[''];
      this.serverErrors.set(Object.fromEntries(Object.entries(errs).map(([k, v]) => [k.replace(/^body\./, ''), v])));
      this.general.set(general || (Object.keys(errs).length ? null : problemMessage(p) || p?.title || null));
    } finally {
      this.busy.set(false);
    }
  }

  protected remove(r: RelationType): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.i18n.t('types.deleteRelationConfirm', { name: r.name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: () => void this.doRemove(r),
    });
  }

  private async doRemove(r: RelationType): Promise<void> {
    try {
      await this.api.deleteRelationType(r.key);
    } catch {
      // The global error handler shows the problem (e.g. relation type still in use).
      return;
    }
    await this.catalog.loadRelationTypes(true);
    this.toast.add({ severity: 'success', summary: this.i18n.t('common.deleted'), life: 3000 });
  }
}
