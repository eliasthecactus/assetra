import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TagModule } from 'primeng/tag';
import { TextareaModule } from 'primeng/textarea';
import { AssetType, DEFAULT_STATUSES, EffectiveField } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { Catalog, iconClass } from '../../core/catalog.service';
import { askReloadOnConflict, isConflict } from '../../core/conflict';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';
import { buildAttributesForm, fieldLabel } from '../../schema-ui/attributes-form';
import { DynamicFormComponent } from '../../schema-ui/dynamic-form.component';
import { FieldEditorComponent } from './field-editor.component';
import {
  draftsAsEffective,
  emptyDraft,
  FieldDraft,
  fromDrafts,
  KEY_PATTERN,
  splitTypeErrors,
  statusProblem,
  toDrafts,
} from './type-model';

interface Editing {
  index: number | null;
  draft: FieldDraft;
}

/**
 * Create or edit a type: metadata, lifecycle statuses and fields (custom types), or only the
 * designer-added `custom_fields` of a module type; with a live form preview.
 */
@Component({
  selector: 'app-type-editor',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TagModule,
    TextareaModule,
    DynamicFormComponent,
    FieldEditorComponent,
    TranslatePipe,
  ],
  templateUrl: './type-editor.component.html',
  styleUrl: './type-editor.component.scss',
})
export class TypeEditorComponent {
  private readonly api = inject(TypesApi);
  private readonly catalog = inject(Catalog);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  protected readonly i18n = inject(I18n);

  /** Type to edit; `null` creates a new custom type. */
  readonly type = input<AssetType | null>(null);
  /** Preselected parent for a new type. */
  readonly parentKey = input<string | null>(null);
  /** All types (incl. disabled), for parent and reference pickers. */
  readonly types = input<AssetType[]>([]);
  readonly saved = output<string>();
  readonly cancelled = output<void>();

  protected readonly base = signal<AssetType | null>(null);
  protected readonly key = signal('');
  protected readonly name = signal('');
  protected readonly description = signal('');
  protected readonly icon = signal('');
  protected readonly parent = signal<string | null>(null);
  protected readonly isAbstract = signal(false);
  protected readonly statuses = signal<string[]>([]);
  protected readonly newStatus = signal('');
  protected readonly drafts = signal<FieldDraft[]>([]);
  protected readonly editing = signal<Editing | null>(null);
  protected readonly busy = signal(false);
  protected readonly attempted = signal(false);
  protected readonly metaErrors = signal<Record<string, string>>({});
  protected readonly fieldErrs = signal<Record<string, string>>({});
  protected readonly general = signal<string | null>(null);

  protected readonly isNew = computed(() => this.base() === null);
  /** Module type: only `custom_fields` are editable. */
  protected readonly moduleType = computed(() => {
    const b = this.base();
    return !!b && !b.editable;
  });
  protected readonly typeKey = computed(() => this.base()?.key ?? this.key());
  protected readonly iconPreview = computed(() => iconClass(this.icon() || null));
  /** i18n key below `types.err.` for the status being typed, or null. */
  protected readonly statusError = computed(() => statusProblem(this.newStatus()));
  protected readonly statusPatternOk = computed(() => !this.statusError());

  protected readonly parentOptions = computed(() =>
    this.types()
      .map((t) => ({ value: t.key, label: `${t.name} (${t.key})` }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );

  /** Fields not edited here: inherited ones, plus module-defined fields of a module type. */
  protected readonly fixedFields = computed<EffectiveField[]>(() => {
    const b = this.base();
    if (!b) return this.types().find((t) => t.key === this.parent())?.effective_fields ?? [];
    if (b.editable) return b.effective_fields.filter((f) => f.inherited_from !== b.key);
    return b.effective_fields.filter((f) => !(f.custom && f.inherited_from === b.key));
  });

  protected readonly previewFields = computed<EffectiveField[]>(() => [
    ...this.fixedFields(),
    ...draftsAsEffective(this.drafts(), this.typeKey() || 'new', this.moduleType()),
  ]);
  protected readonly previewForm = computed(() => buildAttributesForm(this.previewFields(), {}, { useDefaults: true }));

  protected readonly metaProblems = computed(() => {
    const out: Record<string, string> = {};
    if (this.moduleType()) return out;
    if (this.isNew() && !KEY_PATTERN.test(this.key())) out['key'] = this.i18n.t('types.err.keyPattern');
    else if (this.isNew() && this.types().some((t) => t.key === this.key())) out['key'] = this.i18n.t('types.err.keyTaken');
    if (!this.name().trim()) out['name'] = this.i18n.t('validation.required');
    return out;
  });
  protected readonly shownMeta = computed(() => ({
    ...(this.attempted() ? this.metaProblems() : {}),
    ...this.metaErrors(),
  }));

  constructor() {
    effect(() => {
      const t = this.type();
      const parent = this.parentKey();
      untracked(() => this.reset(t, parent));
    });
  }

  private reset(t: AssetType | null, parent: string | null): void {
    this.base.set(t);
    this.key.set(t?.key ?? '');
    this.name.set(t?.name ?? '');
    this.description.set(t?.description ?? '');
    this.icon.set(t?.icon ?? '');
    this.parent.set(t ? t.parent_key : parent);
    this.isAbstract.set(t?.is_abstract ?? false);
    // Own statuses are only known for custom types; the effective list is the starting point.
    this.statuses.set(t ? [...t.statuses] : []);
    this.drafts.set(toDrafts(t ? (t.editable ? t.fields : t.custom_fields) : {}));
    this.editing.set(null);
    this.attempted.set(false);
    this.metaErrors.set({});
    this.fieldErrs.set({});
    this.general.set(null);
  }

  protected label(f: { name: string; label?: string | null }): string {
    return fieldLabel(f);
  }

  protected fixedSource(f: EffectiveField): string {
    return this.catalog.typeName(f.inherited_from) || f.inherited_from;
  }

  // Statuses

  protected addStatus(): void {
    const s = this.newStatus().trim();
    if (!s || statusProblem(s)) return;
    if (!this.statuses().includes(s)) this.statuses.update((list) => [...list, s]);
    this.newStatus.set('');
  }

  protected removeStatus(s: string): void {
    this.statuses.update((list) => list.filter((x) => x !== s));
  }

  protected moveStatus(index: number, delta: number): void {
    this.statuses.update((list) => move(list, index, delta));
  }

  protected useDefaultStatuses(): void {
    this.statuses.set([...DEFAULT_STATUSES]);
  }

  // Fields

  protected takenNames(exceptIndex: number | null): string[] {
    return [
      ...this.fixedFields().map((f) => f.name),
      ...this.drafts()
        .filter((_, i) => i !== exceptIndex)
        .map((d) => d.name),
    ];
  }

  protected addField(): void {
    this.editing.set({ index: null, draft: emptyDraft() });
  }

  protected editField(index: number): void {
    this.editing.set({ index, draft: this.drafts()[index] });
  }

  protected applyField(draft: FieldDraft): void {
    const e = this.editing();
    if (!e) return;
    if (e.index === null) this.drafts.update((list) => [...list, draft]);
    else {
      const old = this.drafts()[e.index].name;
      this.drafts.update((list) => list.map((d, i) => (i === e.index ? draft : d)));
      if (old !== draft.name || this.fieldErrs()[old]) {
        this.fieldErrs.update((errs) => {
          const next = { ...errs };
          delete next[old];
          return next;
        });
      }
    }
    this.editing.set(null);
  }

  protected removeField(index: number): void {
    const d = this.drafts()[index];
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.i18n.t('types.removeFieldConfirm', { name: d.name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.remove'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: () => this.drafts.update((list) => list.filter((_, i) => i !== index)),
    });
  }

  protected moveField(index: number, delta: number, event?: Event): void {
    this.drafts.update((list) => move(list, index, delta));
    // Keep keyboard focus on the moved row's button.
    const target = index + delta;
    const which = (event?.currentTarget as HTMLElement | null)?.dataset['dir'] ?? (delta < 0 ? 'up' : 'down');
    queueMicrotask(() =>
      globalThis.document
        ?.querySelector<HTMLElement>(`[data-field-row="${target}"] [data-dir="${which}"] button`)
        ?.focus(),
    );
  }

  // Save

  protected async save(): Promise<void> {
    this.attempted.set(true);
    this.metaErrors.set({});
    this.fieldErrs.set({});
    this.general.set(null);
    if (Object.keys(this.metaProblems()).length) return;
    const b = this.base();
    const fields = fromDrafts(this.drafts());
    const statuses = this.statuses().length ? this.statuses() : null;
    this.busy.set(true);
    try {
      let result: AssetType;
      if (!b) {
        result = await this.api.create(
          {
            key: this.key(),
            name: this.name().trim(),
            description: this.description().trim(),
            icon: this.icon().trim() || undefined,
            parent_key: this.parent(),
            is_abstract: this.isAbstract(),
            fields,
            statuses,
          },
          { silent: true },
        );
      } else if (b.editable) {
        result = await this.api.update(
          b.key,
          b.version,
          {
            name: this.name().trim(),
            description: this.description().trim(),
            icon: this.icon().trim(),
            is_abstract: this.isAbstract(),
            fields,
            statuses,
          },
          { silent: true },
        );
      } else {
        result = await this.api.update(b.key, b.version, { custom_fields: fields }, { silent: true });
      }
      await this.catalog.loadTypes(true);
      this.toast.add({ severity: 'success', summary: this.i18n.t('types.saved', { name: result.name }), life: 3000 });
      this.saved.emit(result.key);
    } catch (err) {
      await this.handleError(err);
    } finally {
      this.busy.set(false);
    }
  }

  private async handleError(err: unknown): Promise<void> {
    const b = this.base();
    if (b && isConflict(err)) {
      if (await askReloadOnConflict(this.confirm, this.i18n)) {
        try {
          const fresh = await this.api.get(b.key);
          this.reset(fresh, null);
        } catch {
          this.general.set(this.i18n.t('errors.loadFailed'));
        }
      } else {
        this.general.set(this.i18n.t('types.conflictKept'));
      }
      return;
    }
    const p = problemOf(err);
    const { meta, fields } = splitTypeErrors(fieldErrors(p));
    const general = meta[''];
    delete meta[''];
    this.metaErrors.set(meta);
    this.fieldErrs.set(fields);
    const text = [general, !Object.keys(meta).length && !Object.keys(fields).length && !general ? problemMessage(p) || p?.title : null]
      .filter(Boolean)
      .join('\n');
    this.general.set(text || (Object.keys(meta).length || Object.keys(fields).length ? this.i18n.t('errors.validation') : null));
  }
}

function move<T>(list: T[], index: number, delta: number): T[] {
  const target = index + delta;
  if (target < 0 || target >= list.length) return list;
  const next = [...list];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}
