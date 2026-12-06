import { Component, computed, inject, input, OnInit, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TextareaModule } from 'primeng/textarea';
import { ConnectorsApi } from '../../api/connectors.api';
import { AssetType, ConnectorInstance, ConnectorKind, FIELD_TYPES, FieldDef, FieldType, Sensitivity } from '../../api/models';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { FieldInputComponent } from '../../schema-ui/field-input.component';
import { FieldListInputComponent } from '../../schema-ui/field-list-input.component';
import {
  cleanFieldDef,
  ENUM_TYPES,
  FieldDraft,
  NOTIFY_TYPES,
  RANGE_TYPES,
  REGEX_TYPES,
  validateDraft,
} from './type-model';

/** Editor for one field definition with every option of `FieldDef`. */
@Component({
  selector: 'app-field-editor',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TextareaModule,
    FieldInputComponent,
    FieldListInputComponent,
    TranslatePipe,
  ],
  template: `
    @let d = draft();
    @let e = shownErrors();
    <form class="stack" (ngSubmit)="submit()" novalidate>
      <div class="form-grid">
        <div class="field">
          <label for="fe-name" class="required">{{ 'types.field.name' | t }}</label>
          <input
            pInputText
            id="fe-name"
            name="name"
            class="mono"
            [ngModel]="d.name"
            (ngModelChange)="setName($event)"
            [invalid]="!!e['name']"
            [attr.aria-invalid]="!!e['name']"
            [attr.aria-describedby]="e['name'] ? 'fe-name-error' : 'fe-name-help'"
            autocomplete="off"
            spellcheck="false"
          />
          @if (e['name']) {
            <span class="error-text" id="fe-name-error">{{ 'types.err.' + e['name'] | t }}</span>
          } @else {
            <span class="help" id="fe-name-help">{{ 'types.field.nameHelp' | t }}</span>
          }
        </div>
        <div class="field">
          <label for="fe-type">{{ 'types.field.type' | t }}</label>
          <p-select
            inputId="fe-type"
            name="type"
            [options]="typeOptions()"
            optionLabel="label"
            optionValue="value"
            [ngModel]="d.def.type"
            (ngModelChange)="setType($event)"
            [filter]="true"
            appendTo="body"
            [fluid]="true"
          />
        </div>
        <div class="field">
          <label for="fe-label">{{ 'types.field.label' | t }}</label>
          <input pInputText id="fe-label" name="label" [ngModel]="d.def.label ?? ''" (ngModelChange)="set('label', $event)" />
        </div>
        <div class="field">
          <label for="fe-group">{{ 'types.field.group' | t }}</label>
          <input
            pInputText
            id="fe-group"
            name="group"
            [ngModel]="d.def.group ?? ''"
            (ngModelChange)="set('group', $event)"
            aria-describedby="fe-group-help"
          />
          <span class="help" id="fe-group-help">{{ 'types.field.groupHelp' | t }}</span>
        </div>
        <div class="field wide">
          <label for="fe-help">{{ 'types.field.help' | t }}</label>
          <input pInputText id="fe-help" name="help" [ngModel]="d.def.help ?? ''" (ngModelChange)="set('help', $event)" />
        </div>
      </div>

      <fieldset class="group">
        <legend>{{ 'types.field.options' | t }}</legend>
        <div class="checks">
          <div class="field-check">
            <p-checkbox inputId="fe-required" name="required" [binary]="true" [ngModel]="!!d.def.required" (ngModelChange)="set('required', $event)" />
            <label for="fe-required">{{ 'types.field.required' | t }}</label>
          </div>
          <div class="field-check">
            <p-checkbox inputId="fe-unique" name="unique" [binary]="true" [ngModel]="!!d.def.unique" (ngModelChange)="set('unique', $event)" />
            <label for="fe-unique">{{ 'types.field.unique' | t }}</label>
          </div>
          <div class="field-check">
            <p-checkbox inputId="fe-many" name="many" [binary]="true" [ngModel]="!!d.def.many" (ngModelChange)="setMany($event)" />
            <label for="fe-many">{{ 'types.field.many' | t }}</label>
          </div>
          <div class="field-check">
            <p-checkbox inputId="fe-ai" name="ai_excluded" [binary]="true" [ngModel]="!!d.def.ai_excluded" (ngModelChange)="set('ai_excluded', $event)" />
            <label for="fe-ai" class="check-label">
              {{ 'types.field.aiExcluded' | t }}
              <span class="help" data-testid="fe-ai-hint">{{ 'types.field.aiExcludedHint' | t }}</span>
            </label>
          </div>
        </div>
        <div class="form-grid">
          <div class="field">
            <label for="fe-sensitivity">{{ 'types.field.sensitivity' | t }}</label>
            <p-select
              inputId="fe-sensitivity"
              name="sensitivity"
              [options]="sensitivityOptions()"
              optionLabel="label"
              optionValue="value"
              [ngModel]="d.def.sensitivity ?? 'internal'"
              (ngModelChange)="set('sensitivity', $event)"
              appendTo="body"
              [fluid]="true"
            />
          </div>
          <div class="field wide">
            <label for="fe-sot">{{ 'types.field.sourceOfTruth' | t }}</label>
            <p-select
              inputId="fe-sot"
              name="source_of_truth"
              [options]="sotOptions()"
              optionLabel="label"
              optionValue="value"
              [ngModel]="d.def.source_of_truth ?? ''"
              (ngModelChange)="setSourceOfTruth($event)"
              [filter]="sotOptions().length > 6"
              appendTo="body"
              [fluid]="true"
              [attr.aria-describedby]="'fe-sot-help'"
              data-testid="fe-sot"
            />
            @if (sotWarning(); as w) {
              <p-message severity="warn" size="small" data-testid="fe-sot-warning">{{ w }}</p-message>
            }
            <span class="help" id="fe-sot-help" data-testid="fe-sot-hint">{{ sotHelp() }} {{ 'types.field.sourceOfTruthRules' | t }}</span>
          </div>

          @if (isEnum()) {
            <div class="field wide">
              <label for="fe-values" class="required">{{ 'types.field.values' | t }}</label>
              <textarea
                pTextarea
                id="fe-values"
                name="values"
                rows="4"
                [ngModel]="valuesText()"
                (ngModelChange)="setValues($event)"
                [invalid]="!!e['values']"
                [attr.aria-invalid]="!!e['values']"
                [attr.aria-describedby]="e['values'] ? 'fe-values-error' : 'fe-values-help'"
              ></textarea>
              @if (e['values']) {
                <span class="error-text" id="fe-values-error">{{ 'types.err.' + e['values'] | t }}</span>
              } @else {
                <span class="help" id="fe-values-help">{{ 'types.field.valuesHelp' | t }}</span>
              }
            </div>
          }
          @if (hasRegex()) {
            <div class="field">
              <label for="fe-regex">{{ 'types.field.regex' | t }}</label>
              <input
                pInputText
                id="fe-regex"
                name="regex"
                class="mono"
                [ngModel]="d.def.regex ?? ''"
                (ngModelChange)="set('regex', $event)"
                [invalid]="!!e['regex']"
                [attr.aria-invalid]="!!e['regex']"
                [attr.aria-describedby]="e['regex'] ? 'fe-regex-error' : 'fe-regex-help'"
                spellcheck="false"
              />
              @if (e['regex']) {
                <span class="error-text" id="fe-regex-error">{{ 'types.err.' + e['regex'] | t }}</span>
              } @else {
                <span class="help" id="fe-regex-help">{{ 'types.field.regexHelp' | t }}</span>
              }
            </div>
          }
          @if (d.def.type === 'asset_ref') {
            <div class="field">
              <label for="fe-ref">{{ 'types.field.refType' | t }}</label>
              <p-select
                inputId="fe-ref"
                name="ref_type"
                [options]="refTypeOptions()"
                optionLabel="label"
                optionValue="value"
                [ngModel]="d.def.ref_type ?? null"
                (ngModelChange)="set('ref_type', $event)"
                [showClear]="true"
                [filter]="true"
                [placeholder]="'types.field.anyType' | t"
                appendTo="body"
                [fluid]="true"
              />
            </div>
          }
          @if (hasRange()) {
            <div class="field">
              <label for="fe-min">{{ 'types.field.min' | t }}</label>
              <input pInputText id="fe-min" name="min" type="number" step="any" [ngModel]="d.def.min ?? null" (ngModelChange)="setNumber('min', $event)" />
            </div>
            <div class="field">
              <label for="fe-max">{{ 'types.field.max' | t }}</label>
              <input
                pInputText
                id="fe-max"
                name="max"
                type="number"
                step="any"
                [ngModel]="d.def.max ?? null"
                (ngModelChange)="setNumber('max', $event)"
                [invalid]="!!e['max']"
                [attr.aria-invalid]="!!e['max']"
                [attr.aria-describedby]="e['max'] ? 'fe-max-error' : null"
              />
              @if (e['max']) {
                <span class="error-text" id="fe-max-error">{{ 'types.err.' + e['max'] | t }}</span>
              }
            </div>
          }
          @if (hasNotify()) {
            <div class="field">
              <label for="fe-notify">{{ 'types.field.notifyBeforeDays' | t }}</label>
              <input
                pInputText
                id="fe-notify"
                name="notify_before_days"
                type="number"
                min="0"
                step="1"
                [ngModel]="d.def.notify_before_days ?? null"
                (ngModelChange)="setNumber('notify_before_days', $event)"
                [invalid]="!!e['notify_before_days']"
                [attr.aria-invalid]="!!e['notify_before_days']"
                [attr.aria-describedby]="e['notify_before_days'] ? 'fe-notify-error' : 'fe-notify-help'"
              />
              @if (e['notify_before_days']) {
                <span class="error-text" id="fe-notify-error">{{ 'types.err.' + e['notify_before_days'] | t }}</span>
              } @else {
                <span class="help" id="fe-notify-help" data-testid="fe-notify-hint">{{ 'types.field.notifyHint' | t }}</span>
              }
            </div>
          }
          <div class="field" [class.wide]="d.def.many || d.def.type === 'text' || d.def.type === 'multi_enum'">
            @if (d.def.many || d.def.type === 'money') {
              <span class="label" id="fe-default-label">{{ 'types.field.default' | t }}</span>
            } @else {
              <label for="fe-default">{{ 'types.field.default' | t }}</label>
            }
            @if (d.def.many) {
              <app-field-list-input
                [field]="defaultField()"
                inputId="fe-default"
                [label]="'types.field.default' | t"
                labelledBy="fe-default-label"
                [invalid]="!!e['default']"
                [ngModel]="d.def.default ?? []"
                (ngModelChange)="set('default', $event)"
                [ngModelOptions]="{ standalone: true }"
              />
            } @else {
              <app-field-input
                [field]="defaultField()"
                inputId="fe-default"
                [ariaLabel]="d.def.type === 'money' ? ('types.field.default' | t) : null"
                [invalid]="!!e['default']"
                [describedBy]="e['default'] ? 'fe-default-error' : null"
                [ngModel]="d.def.default ?? null"
                (ngModelChange)="set('default', $event)"
                [ngModelOptions]="{ standalone: true }"
              />
            }
            @if (e['default']) {
              <span class="error-text" id="fe-default-error">{{ 'types.err.' + e['default'] | t }}</span>
            }
          </div>
        </div>
      </fieldset>

      @if (serverError()) {
        <p class="error-text" role="alert">{{ serverError() }}</p>
      }
      <div class="form-actions">
        <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="cancelled.emit()" />
        <p-button type="submit" [label]="'types.field.apply' | t" icon="pi pi-check" data-testid="field-apply" />
      </div>
    </form>
  `,
  styles: `
    .checks {
      display: flex;
      flex-wrap: wrap;
      gap: 0.5rem 1.5rem;
      margin-bottom: 0.75rem;
    }
    .check-label {
      display: flex;
      flex-direction: column;
    }
  `,
})
export class FieldEditorComponent implements OnInit {
  private readonly i18n = inject(I18n);
  private readonly connectorsApi = inject(ConnectorsApi);
  /** Connector kinds and instances for the source-of-truth select (empty without `connectors:read`). */
  private readonly kinds = signal<ConnectorKind[]>([]);
  private readonly instances = signal<ConnectorInstance[]>([]);

  readonly initial = input.required<FieldDraft>();
  /** Names already used in the lineage (excluding this field's original name). */
  readonly takenNames = input<string[]>([]);
  readonly types = input<AssetType[]>([]);
  readonly serverError = input<string | null>(null);
  readonly done = output<FieldDraft>();
  readonly cancelled = output<void>();

  protected readonly draft = signal<FieldDraft>({ name: '', def: { type: 'string' } });
  private readonly attempted = signal(false);
  private readonly touchedName = signal(false);

  protected readonly errors = computed(() => validateDraft(this.draft(), this.takenNames()));
  /** Errors are shown after a submit attempt; the name error also once the name was edited. */
  protected readonly shownErrors = computed(() => {
    const all = this.errors();
    if (this.attempted()) return all;
    const out: Record<string, string> = { ...all };
    if (!this.touchedName()) delete out['name'];
    return out;
  });

  protected readonly isEnum = computed(() => ENUM_TYPES.has(this.draft().def.type));
  protected readonly hasRegex = computed(() => REGEX_TYPES.has(this.draft().def.type));
  protected readonly hasRange = computed(() => RANGE_TYPES.has(this.draft().def.type));
  protected readonly hasNotify = computed(() => NOTIFY_TYPES.has(this.draft().def.type));
  protected readonly valuesText = computed(() => (this.draft().def.values ?? []).join('\n'));
  /** The definition itself drives the default value editor (without `required`). */
  protected readonly defaultField = computed<FieldDef>(() => ({ ...cleanFieldDef(this.draft().def), required: false }));

  protected readonly typeOptions = computed(() => {
    this.i18n.lang();
    return FIELD_TYPES.map((t) => ({ value: t, label: `${this.i18n.t('fieldTypes.' + t)} (${t})` }));
  });
  protected readonly sensitivityOptions = computed(() => {
    this.i18n.lang();
    return (['public', 'internal', 'confidential'] as Sensitivity[]).map((s) => ({
      value: s,
      label: this.i18n.t('sensitivity.' + s),
    }));
  });
  protected readonly refTypeOptions = computed(() =>
    this.types()
      .map((t) => ({ value: t.key, label: `${t.name} (${t.key})` }))
      .sort((a, b) => a.label.localeCompare(b.label)),
  );

  /** `source_of_truth` choices (contract: unset, `manual`, `kind:<kind>`, `connector:<id>`); an unknown stored value stays selectable. */
  protected readonly sotOptions = computed(() => {
    this.i18n.lang();
    const options = [
      { value: '', label: this.i18n.t('types.field.sotDefault') },
      { value: 'manual', label: this.i18n.t('types.field.sotManual') },
      ...this.kinds().map((k) => ({ value: `kind:${k.key}`, label: this.i18n.t('types.field.sotKind', { name: k.name, key: k.key }) })),
      ...this.instances().map((c) => ({ value: `connector:${c.id}`, label: this.i18n.t('types.field.sotInstance', { name: c.name, id: c.id }) })),
    ];
    const current = this.draft().def.source_of_truth ?? '';
    if (current && !options.some((o) => o.value === current)) options.push({ value: current, label: current });
    return options;
  });

  /** Explanation of the selected value. */
  protected readonly sotHelp = computed(() => {
    const v = this.draft().def.source_of_truth ?? '';
    if (!v) return this.i18n.t('types.field.sotHelpDefault');
    if (v === 'manual') return this.i18n.t('types.field.sotHelpManual');
    if (v.startsWith('kind:')) return this.i18n.t('types.field.sotHelpKind');
    if (v.startsWith('connector:')) return this.i18n.t('types.field.sotHelpInstance');
    return this.i18n.t('types.field.sotHelpManual');
  });

  /** Stored values that break the syntax (treated as `manual` by the server) or name an unknown kind/instance. */
  protected readonly sotWarning = computed(() => {
    const v = this.draft().def.source_of_truth ?? '';
    if (!v || v === 'manual') return null;
    const m = /^(kind|connector):(.+)$/.exec(v);
    if (!m) return this.i18n.t('types.field.sotInvalid', { value: v });
    const known = m[1] === 'kind' ? this.kinds().some((k) => k.key === m[2]) : this.instances().some((c) => c.id === m[2]);
    // Without connectors:read the lists stay empty: no warning then.
    const loaded = m[1] === 'kind' ? this.kinds().length > 0 : this.instances().length > 0;
    return loaded && !known ? this.i18n.t('types.field.sotUnknown', { value: v }) : null;
  });

  ngOnInit(): void {
    this.connectorsApi.kinds(true, { silent: true }).then(
      (r) => this.kinds.set(r.items),
      () => this.kinds.set([]),
    );
    this.connectorsApi.list({}, { silent: true }).then(
      (r) => this.instances.set(r.items),
      () => this.instances.set([]),
    );
    const d = this.initial();
    this.draft.set({ name: d.name, def: { sensitivity: 'internal', ...d.def, values: d.def.values ? [...d.def.values] : d.def.values } });
  }

  protected setSourceOfTruth(value: string | null): void {
    this.set('source_of_truth', value ? value : null);
  }

  protected setName(name: string): void {
    this.touchedName.set(true);
    this.draft.update((d) => ({ ...d, name: (name ?? '').trim() }));
  }

  protected set<K extends keyof FieldDef>(key: K, value: FieldDef[K]): void {
    this.draft.update((d) => ({ ...d, def: { ...d.def, [key]: value } }));
  }

  protected setType(type: FieldType): void {
    // A default of another type is meaningless: reset it with the type.
    this.draft.update((d) => ({ ...d, def: { ...d.def, type, default: null } }));
  }

  protected setMany(many: boolean): void {
    this.draft.update((d) => ({ ...d, def: { ...d.def, many, default: null } }));
  }

  protected setValues(text: string): void {
    // Raw lines are kept while typing; cleanFieldDef trims and drops empty lines on apply.
    this.set('values', (text ?? '').split('\n'));
  }

  protected setNumber(key: 'min' | 'max' | 'notify_before_days', raw: unknown): void {
    const n = raw === '' || raw === null || raw === undefined ? null : Number(raw);
    this.set(key, n === null || Number.isNaN(n) ? null : n);
  }

  protected submit(): void {
    this.attempted.set(true);
    if (Object.keys(this.errors()).length) {
      globalThis.document?.querySelector<HTMLElement>('app-field-editor [aria-invalid="true"]')?.focus();
      return;
    }
    const d = this.draft();
    this.done.emit({ name: d.name, def: cleanFieldDef(d.def) });
  }
}
