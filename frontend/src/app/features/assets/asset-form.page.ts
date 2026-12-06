import { Component, computed, DestroyRef, effect, inject, input, signal, untracked } from '@angular/core';
import { FormControl, FormGroup, FormsModule, ReactiveFormsModule, Validators } from '@angular/forms';
import { CanDeactivateFn, Router, RouterLink } from '@angular/router';
import { merge, Subscription } from 'rxjs';
import { ConfirmationService, MessageService } from 'primeng/api';
import { AutoCompleteCompleteEvent, AutoCompleteModule } from 'primeng/autocomplete';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { AssetsApi } from '../../api/assets.api';
import { Asset, AssetCreate, AssetPatch, AssetType, CRITICALITIES, DEFAULT_STATUSES, FieldDef } from '../../api/models';
import { askReloadOnConflict, isConflict, isFieldConflict } from '../../core/conflict';
import { Catalog, iconClass } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import {
  AttributesForm,
  buildAttributesForm,
  createAttributes,
  mapServerErrors,
  patchAttributes,
} from '../../schema-ui/attributes-form';
import { ConnectorHintComponent } from '../../schema-ui/connector-hint.component';
import { DynamicFormComponent } from '../../schema-ui/dynamic-form.component';
import { FieldInputComponent } from '../../schema-ui/field-input.component';
import { connectorIdOf } from './source-badge.component';

const OWNER_FIELD: FieldDef = { type: 'principal_ref' };
const LOCATION_FIELD: FieldDef = { type: 'asset_ref', ref_type: 'location' };
/** Core form controls that connectors can write; their names are also the lock keys. */
/** Core fields the server can lock (CORE_KEYS in the backend); tags cannot be locked. */
const CORE_LOCK_KEYS = ['name', 'status', 'owner_id', 'org_unit_id', 'location_id', 'criticality'] as const;
type CoreLockKey = (typeof CORE_LOCK_KEYS)[number];

/** Comparable form of a form value: empty strings are null, strings trimmed, tags sorted. */
function comparable(value: unknown, sort = false): string {
  let v = typeof value === 'string' ? value.trim() || null : value;
  if (sort && Array.isArray(v)) v = [...(v as unknown[])].sort();
  return JSON.stringify(v ?? null);
}

/** Keys whose current value differs from the value the form was built with. */
function changedKeys(current: Record<string, unknown>, initial: Record<string, unknown>, keys: readonly string[]): Set<string> {
  return new Set(keys.filter((k) => comparable(current[k], k === 'tags') !== comparable(initial[k], k === 'tags')));
}
/** Provenance keys of reference fields without the `_id` suffix. */
const CORE_ALIASES: Record<string, string> = { owner: 'owner_id', org_unit: 'org_unit_id', location: 'location_id' };

interface CoreForm {
  name: FormControl<string>;
  status: FormControl<string | null>;
  owner_id: FormControl<string | null>;
  org_unit_id: FormControl<string | null>;
  location_id: FormControl<string | null>;
  criticality: FormControl<string | null>;
  tags: FormControl<string[]>;
  reason: FormControl<string>;
}

function coreForm(asset: Asset | null, type: AssetType | undefined): FormGroup<CoreForm> {
  return new FormGroup<CoreForm>({
    name: new FormControl(asset?.name ?? '', { nonNullable: true, validators: [Validators.required, Validators.maxLength(255)] }),
    status: new FormControl(asset?.status ?? (type?.statuses?.includes('in_use') ? 'in_use' : (type?.statuses?.[0] ?? null))),
    owner_id: new FormControl(asset?.owner?.id ?? null),
    org_unit_id: new FormControl(asset?.org_unit?.id ?? null),
    location_id: new FormControl(asset?.location?.id ?? null),
    criticality: new FormControl<string | null>(asset?.criticality ?? null),
    tags: new FormControl<string[]>(asset?.tags.map((t) => t.name) ?? [], { nonNullable: true }),
    reason: new FormControl('', { nonNullable: true }),
  });
}

/** Leaving a dirty form asks for confirmation. */
export const unsavedChangesGuard: CanDeactivateFn<AssetFormPage> = (component) => component.canLeave();

/** Create and edit form: core fields plus the schema-driven attribute form of the asset's type. */
@Component({
  selector: 'app-asset-form-page',
  imports: [
    FormsModule,
    ReactiveFormsModule,
    RouterLink,
    AutoCompleteModule,
    ButtonModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TranslatePipe,
    ConnectorHintComponent,
    DynamicFormComponent,
    FieldInputComponent,
  ],
  templateUrl: './asset-form.page.html',
})
export class AssetFormPage {
  private readonly assetsApi = inject(AssetsApi);
  private readonly router = inject(Router);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  /** `:id` for edit; `?type=` preselects the type when creating. */
  readonly id = input<string | undefined>();
  readonly type = input<string | undefined>();

  protected readonly ownerField = OWNER_FIELD;
  protected readonly locationField = LOCATION_FIELD;
  protected readonly iconClass = iconClass;

  protected readonly asset = signal<Asset | null>(null);
  protected readonly loading = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly typesLoaded = signal(false);
  protected readonly busy = signal(false);
  protected readonly submitted = signal(false);
  protected readonly coreErrors = signal<Record<string, string>>({});
  protected readonly attrErrors = signal<Record<string, string>>({});
  protected readonly generalErrors = signal<string[]>([]);
  protected readonly tagSuggestions = signal<string[]>([]);
  protected readonly form = signal<FormGroup<CoreForm>>(coreForm(null, undefined));
  protected readonly attrs = signal<AttributesForm>(buildAttributesForm([]));
  /** Core lock keys and attribute names the user ticked "lock after save" for. */
  protected readonly lockCore = signal<string[]>([]);
  protected readonly lockAttrs = signal<string[]>([]);
  protected pickedType: string | null = null;
  private saved = false;
  /** Bumped on every value change of either form, so the change detection below is reactive. */
  private readonly formRevision = signal(0);
  private readonly initialValues = signal<{ core: Record<string, unknown>; attrs: Record<string, unknown> }>({ core: {}, attrs: {} });
  private formSub?: Subscription;

  protected readonly isEdit = computed(() => !!this.id());
  protected readonly typeKey = computed(() => this.asset()?.type_key ?? this.type() ?? null);
  protected readonly assetType = computed(() => this.catalog.type(this.typeKey()));
  protected readonly fields = computed(() => this.assetType()?.effective_fields ?? []);
  protected readonly redacted = computed(() => this.asset()?.redacted_fields ?? []);
  /**
   * Connector name by lock key for fields whose current value a connector wrote and that are not locked (edit only):
   * the next run overwrites a manual change unless the field gets locked.
   */
  protected readonly connectorHolds = computed<Record<string, string>>(() => {
    const sources = this.asset()?.sources ?? {};
    const holds: Record<string, string> = {};
    for (const [key, src] of Object.entries(sources)) {
      const connectorId = connectorIdOf(src?.source);
      if (!connectorId || src.locked) continue;
      const lockKey = key in CORE_ALIASES ? CORE_ALIASES[key] : key;
      holds[lockKey] = src.connector?.name || connectorId;
    }
    return holds;
  });
  /** Core lock keys and attribute names whose value the user changed compared with the loaded asset. */
  private readonly changed = computed(() => {
    this.formRevision();
    const initial = this.initialValues();
    const attrs = this.attrs();
    return {
      core: changedKeys(this.form().getRawValue(), initial.core, CORE_LOCK_KEYS),
      attrs: changedKeys(attrs.getRawValue(), initial.attrs, Object.keys(attrs.controls)),
    };
  });
  /** Connector hints shown: only for connector-held fields the user changed. */
  protected readonly coreHolds = computed<Record<string, string>>(() => {
    const holds = this.connectorHolds();
    const changed = this.changed().core;
    return Object.fromEntries(CORE_LOCK_KEYS.filter((k) => k in holds && changed.has(k)).map((k) => [k, holds[k]]));
  });
  protected readonly attrHolds = computed<Record<string, string>>(() => {
    const holds = this.connectorHolds();
    const changed = this.changed().attrs;
    return Object.fromEntries(
      this.fields()
        .filter((f) => f.name in holds && changed.has(f.name))
        .map((f) => [f.name, holds[f.name]]),
    );
  });
  protected readonly typeChoices = computed(() =>
    this.catalog
      .concreteTypes()
      .map((t) => ({ label: t.name, value: t.key, icon: iconClass(t.icon) }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );
  protected readonly statusOptions = computed(() => {
    this.i18n.lang();
    const statuses = this.assetType()?.statuses?.length ? this.assetType()!.statuses : DEFAULT_STATUSES;
    return statuses.map((s) => ({ label: this.i18n.status(s), value: s }));
  });
  protected readonly criticalityOptions = computed(() => {
    this.i18n.lang();
    return CRITICALITIES.map((c) => ({ label: this.i18n.criticality(c), value: c }));
  });
  protected readonly orgUnitOptions = computed(() =>
    this.catalog
      .orgUnits()
      .map((o) => ({ label: o.name, value: o.id }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );

  constructor() {
    void Promise.all([this.catalog.loadTypes(), this.catalog.loadOrgUnits(), this.catalog.loadTags()])
      .catch(() => undefined)
      .finally(() => this.typesLoaded.set(true));

    // Edit: load the asset whenever the id changes.
    effect(() => {
      const id = this.id();
      untracked(() => {
        if (id) void this.load(id);
        else this.asset.set(null);
      });
    });

    // (Re)build the forms when the type definition or the loaded asset changes.
    effect(() => {
      const asset = this.asset();
      const type = this.assetType();
      const fields = this.fields();
      const redacted = this.redacted();
      untracked(() => {
        if (this.isEdit() && !asset) return;
        const form = coreForm(asset, type);
        const attrs = buildAttributesForm(fields, asset?.attributes ?? {}, { useDefaults: !asset, redacted });
        this.form.set(form);
        this.attrs.set(attrs);
        this.initialValues.set({ core: form.getRawValue(), attrs: attrs.getRawValue() });
        this.formSub?.unsubscribe();
        this.formSub = merge(form.valueChanges, attrs.valueChanges).subscribe(() => this.formRevision.update((n) => n + 1));
        this.submitted.set(false);
        this.lockCore.set([]);
        this.lockAttrs.set([]);
        this.clearErrors();
      });
    });

    // A field changed back to its loaded value loses its hint and its "lock after save" tick.
    effect(() => {
      const core = this.coreHolds();
      const attrs = this.attrHolds();
      untracked(() => {
        if (this.lockCore().some((k) => !(k in core))) this.lockCore.update((keys) => keys.filter((k) => k in core));
        if (this.lockAttrs().some((k) => !(k in attrs))) this.lockAttrs.update((keys) => keys.filter((k) => k in attrs));
      });
    });

    inject(DestroyRef).onDestroy(() => this.formSub?.unsubscribe());
  }

  private async load(id: string): Promise<void> {
    this.loading.set(true);
    this.loadError.set(null);
    try {
      this.asset.set(await this.assetsApi.get(id, { silent: true }));
    } catch (err) {
      const p = problemOf(err);
      this.loadError.set(problemMessage(p) || p?.title || this.i18n.t('errors.loadFailed'));
    } finally {
      this.loading.set(false);
    }
  }

  protected chooseType(): void {
    if (this.pickedType) void this.router.navigate([], { queryParams: { type: this.pickedType } });
  }

  protected searchTags(event: AutoCompleteCompleteEvent): void {
    const q = (event.query ?? '').trim();
    const lower = q.toLowerCase();
    const names = this.catalog.tags().map((t) => t.name);
    const matches = names.filter((n) => n.toLowerCase().includes(lower)).slice(0, 20);
    this.tagSuggestions.set(q && !names.some((n) => n.toLowerCase() === lower) ? [q, ...matches] : matches);
  }

  private clearErrors(): void {
    this.coreErrors.set({});
    this.attrErrors.set({});
    this.generalErrors.set([]);
  }

  /** Connector name for the hint below a changed core field, null when no connector holds its value. */
  protected coreHold(key: CoreLockKey): string | null {
    return this.coreHolds()[key] ?? null;
  }

  protected setLockCore(key: CoreLockKey, lock: boolean): void {
    const rest = this.lockCore().filter((k) => k !== key);
    this.lockCore.set(lock ? [...rest, key] : rest);
  }

  /** Ticked lock keys whose hint is still shown (changed and held by a connector). */
  private locksToApply(): string[] {
    const holds = this.coreHolds();
    const core = this.lockCore().filter((k) => k in holds);
    const attrs = this.lockAttrs().filter((k) => k in this.attrHolds());
    return [...new Set([...core, ...attrs])];
  }

  protected coreError(name: keyof CoreForm): string | null {
    const server = this.coreErrors()[name] ?? this.coreErrors()[name.replace(/_id$/, '')];
    if (server) return server;
    const ctrl = this.form().controls[name];
    if (!ctrl.errors || !(ctrl.touched || this.submitted())) return null;
    if (ctrl.errors['required']) return this.i18n.t('validation.required');
    if (ctrl.errors['maxlength']) return this.i18n.t('assets.form.tooLong');
    return null;
  }

  protected async submit(): Promise<void> {
    this.submitted.set(true);
    this.clearErrors();
    const form = this.form();
    const attrs = this.attrs();
    form.markAllAsTouched();
    attrs.markAllAsTouched();
    const type = this.assetType();
    if (form.invalid || attrs.invalid || !type) {
      this.generalErrors.set([this.i18n.t('errors.validation')]);
      this.focusFirstError();
      return;
    }
    const v = form.getRawValue();
    this.busy.set(true);
    try {
      const asset = this.asset();
      let result: Asset;
      if (asset) {
        const patch = this.patchBody(asset, v, attrs);
        const locks = this.locksToApply();
        if (!Object.keys(patch).filter((k) => k !== 'reason').length) {
          if (locks.length) await this.applyLocks(asset, locks, v.reason);
          this.saved = true;
          await this.router.navigate(['/assets', asset.id]);
          return;
        }
        result = await this.assetsApi.update(asset.id, asset.version, patch, { silent: true });
        if (locks.length) await this.applyLocks(result, locks, v.reason);
      } else {
        const body: AssetCreate = {
          type_key: type.key,
          name: v.name.trim(),
          status: v.status ?? undefined,
          owner_id: v.owner_id,
          org_unit_id: v.org_unit_id,
          location_id: v.location_id,
          criticality: v.criticality,
          attributes: createAttributes(attrs, this.fields()),
          tags: v.tags,
          reason: v.reason.trim() || undefined,
        };
        result = await this.assetsApi.create(body, { silent: true });
      }
      this.saved = true;
      this.toast.add({
        severity: 'success',
        summary: this.i18n.t(asset ? 'assets.form.updated' : 'assets.form.created', { name: result.name }),
        life: 3000,
      });
      await this.router.navigate(['/assets', result.id]);
    } catch (err) {
      await this.handleError(err);
    } finally {
      this.busy.set(false);
    }
  }

  /** Locks the ticked fields after the save; a failure keeps the saved change and only warns. */
  private async applyLocks(asset: Asset, lock: string[], reason: string): Promise<void> {
    try {
      await this.assetsApi.locks(asset.id, { lock, reason: reason.trim() || null }, { silent: true });
    } catch (err) {
      const p = problemOf(err);
      this.toast.add({
        severity: 'warn',
        summary: this.i18n.t('assets.form.lockAfterSaveFailed'),
        detail: problemMessage(p) || p?.title || this.i18n.t('errors.generic'),
        life: 8000,
      });
    }
  }

  private patchBody(asset: Asset, v: ReturnType<FormGroup<CoreForm>['getRawValue']>, attrs: AttributesForm): AssetPatch {
    const patch: AssetPatch = {};
    if (v.name.trim() !== asset.name) patch.name = v.name.trim();
    if (v.status && v.status !== asset.status) patch.status = v.status;
    if (v.owner_id !== (asset.owner?.id ?? null)) patch.owner_id = v.owner_id;
    if (v.org_unit_id !== (asset.org_unit?.id ?? null)) patch.org_unit_id = v.org_unit_id;
    if (v.location_id !== (asset.location?.id ?? null)) patch.location_id = v.location_id;
    if (v.criticality !== asset.criticality) patch.criticality = v.criticality;
    const before = asset.tags.map((t) => t.name).sort();
    const after = [...v.tags].sort();
    if (JSON.stringify(before) !== JSON.stringify(after)) patch.tags = v.tags;
    const attributes = patchAttributes(attrs, this.fields(), asset.attributes);
    if (Object.keys(attributes).length) patch.attributes = attributes;
    if (v.reason.trim()) patch.reason = v.reason.trim();
    return patch;
  }

  private async handleError(err: unknown): Promise<void> {
    if (isConflict(err)) {
      const reload = await askReloadOnConflict(this.confirm, this.i18n);
      if (reload && this.id()) await this.load(this.id()!);
      return;
    }
    const p = problemOf(err);
    if (p?.status === 422 || isFieldConflict(err)) {
      const mapped = mapServerErrors(p, this.fields().map((f) => f.name));
      this.coreErrors.set(mapped.core);
      this.attrErrors.set(mapped.attrs);
      const unplaced = Object.entries(mapped.core)
        .filter(([k]) => !(k in this.form().controls) && !(`${k}_id` in this.form().controls))
        .map(([k, m]) => `${k}: ${m}`);
      this.generalErrors.set([...mapped.general, ...unplaced]);
      if (!mapped.general.length && !unplaced.length) this.generalErrors.set([this.i18n.t('errors.validation')]);
      this.focusFirstError();
      return;
    }
    this.generalErrors.set([problemMessage(p) || p?.title || this.i18n.t('errors.generic')]);
  }

  private focusFirstError(): void {
    setTimeout(() => {
      const el = document.querySelector<HTMLElement>('app-asset-form-page [aria-invalid="true"], app-asset-form-page .p-invalid input');
      el?.focus();
    });
  }

  /** Unsaved-changes check used by the route's `canDeactivate`. */
  canLeave(): boolean | Promise<boolean> {
    if (this.saved || (!this.form().dirty && !this.attrs().dirty)) return true;
    return new Promise((resolve) =>
      this.confirm.confirm({
        header: this.i18n.t('common.confirmTitle'),
        message: this.i18n.t('common.unsavedChanges'),
        icon: 'pi pi-exclamation-triangle',
        acceptButtonProps: { label: this.i18n.t('assets.form.leave'), severity: 'danger' },
        rejectButtonProps: { label: this.i18n.t('assets.form.stay'), severity: 'secondary', text: true },
        accept: () => resolve(true),
        reject: () => resolve(false),
      }),
    );
  }
}
