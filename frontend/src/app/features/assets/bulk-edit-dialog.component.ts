import { Component, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { AutoCompleteCompleteEvent, AutoCompleteModule } from 'primeng/autocomplete';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { AssetPatch, CRITICALITIES, EffectiveField, FieldDef } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldLabel, normalizeValue } from '../../schema-ui/attributes-form';
import { FieldInputComponent } from '../../schema-ui/field-input.component';
import { FieldListInputComponent } from '../../schema-ui/field-list-input.component';
import { validateFieldValue } from '../../schema-ui/field-validation';

export interface BulkEditResult {
  patch: AssetPatch;
  addTags: string[];
  removeTags: string[];
  reason: string;
}

const OWNER_FIELD: FieldDef = { type: 'principal_ref' };

/** Bulk update of the selected assets; only properties ticked "change" are written. */
@Component({
  selector: 'app-bulk-edit-dialog',
  imports: [
    FormsModule,
    AutoCompleteModule,
    ButtonModule,
    CheckboxModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TranslatePipe,
    FieldInputComponent,
    FieldListInputComponent,
  ],
  template: `
    <p-dialog
      [visible]="true"
      (visibleChange)="!$event && closed.emit()"
      [modal]="true"
      [header]="'assets.bulk.editTitle' | t: { n: count() }"
      [style]="{ width: 'min(40rem, 96vw)' }"
    >
      <form class="stack" (ngSubmit)="submit()" data-testid="bulk-form">
        <p class="muted small">{{ 'assets.bulk.hint' | t }}</p>
        <div class="rows">
          <p-checkbox inputId="b-status-on" name="statusOn" [binary]="true" [(ngModel)]="statusOn" [ariaLabel]="'assets.bulk.change' | t" />
          <label for="b-status">{{ 'assets.col.status' | t }}</label>
          <p-select
            inputId="b-status"
            name="status"
            [options]="statuses()"
            optionLabel="label"
            optionValue="value"
            [(ngModel)]="status"
            (ngModelChange)="statusOn = true"
            appendTo="body"
            [fluid]="true"
          />

          <p-checkbox inputId="b-owner-on" name="ownerOn" [binary]="true" [(ngModel)]="ownerOn" [ariaLabel]="'assets.bulk.change' | t" />
          <label for="b-owner">{{ 'assets.col.owner' | t }}</label>
          <app-field-input name="owner" [field]="ownerField" inputId="b-owner" [(ngModel)]="owner" (ngModelChange)="ownerOn = true" />

          <p-checkbox inputId="b-org-on" name="orgOn" [binary]="true" [(ngModel)]="orgOn" [ariaLabel]="'assets.bulk.change' | t" />
          <label for="b-org">{{ 'assets.col.orgUnit' | t }}</label>
          <p-select
            inputId="b-org"
            name="org"
            [options]="orgUnits()"
            optionLabel="name"
            optionValue="id"
            [(ngModel)]="orgUnit"
            (ngModelChange)="orgOn = true"
            [showClear]="true"
            [filter]="true"
            appendTo="body"
            [fluid]="true"
          />

          <p-checkbox inputId="b-crit-on" name="critOn" [binary]="true" [(ngModel)]="critOn" [ariaLabel]="'assets.bulk.change' | t" />
          <label for="b-crit">{{ 'assets.col.criticality' | t }}</label>
          <p-select
            inputId="b-crit"
            name="crit"
            [options]="criticalities()"
            optionLabel="label"
            optionValue="value"
            [(ngModel)]="criticality"
            (ngModelChange)="critOn = true"
            [showClear]="true"
            appendTo="body"
            [fluid]="true"
          />

          <span></span>
          <label for="b-add-tags">{{ 'assets.bulk.addTags' | t }}</label>
          <p-autocomplete
            inputId="b-add-tags"
            name="addTags"
            [(ngModel)]="addTags"
            [multiple]="true"
            [suggestions]="tagSuggestions()"
            (completeMethod)="searchTags($event)"
            [addOnBlur]="true"
            separator=","
            [typeahead]="true"
            appendTo="body"
            [fluid]="true"
          />

          <span></span>
          <label for="b-remove-tags">{{ 'assets.bulk.removeTags' | t }}</label>
          <p-autocomplete
            inputId="b-remove-tags"
            name="removeTags"
            [(ngModel)]="removeTags"
            [multiple]="true"
            [suggestions]="tagSuggestions()"
            (completeMethod)="searchTags($event)"
            [forceSelection]="true"
            appendTo="body"
            [fluid]="true"
          />
        </div>

        <fieldset class="group">
          <legend>{{ 'assets.bulk.attribute' | t }}</legend>
          @if (fields().length) {
            <div class="form-grid">
              <div class="field">
                <label for="b-attr-field">{{ 'assets.attrField' | t }}</label>
                <p-select
                  inputId="b-attr-field"
                  name="attrField"
                  [options]="fieldOptions()"
                  optionLabel="label"
                  optionValue="value"
                  [ngModel]="attrName()"
                  (ngModelChange)="selectField($event)"
                  [showClear]="true"
                  [filter]="true"
                  appendTo="body"
                  [fluid]="true"
                />
              </div>
              @if (attrField(); as f) {
                <div class="field">
                  <label [for]="'b-attr-value'">{{ 'assets.bulk.newValue' | t }}</label>
                  @if (f.many) {
                    <app-field-list-input name="attrValue" [field]="f" inputId="b-attr-value" [label]="label(f)" [(ngModel)]="attrValue" />
                  } @else {
                    <app-field-input name="attrValue" [field]="f" inputId="b-attr-value" [(ngModel)]="attrValue" />
                  }
                  <span class="help">{{ 'assets.bulk.emptyClears' | t }}</span>
                  @if (attrError()) {
                    <span class="error-text" role="alert">{{ attrError() }}</span>
                  }
                </div>
              }
            </div>
          } @else {
            <p class="muted small">{{ 'assets.bulk.noCommonFields' | t }}</p>
          }
        </fieldset>

        <div class="field">
          <label for="b-reason">{{ 'common.reason' | t }}</label>
          <input pInputText id="b-reason" name="reason" [(ngModel)]="reason" [fluid]="true" />
          <span class="help">{{ 'common.reasonHint' | t }}</span>
        </div>

        @if (error()) {
          <p-message severity="error"><span class="pre">{{ error() }}</span></p-message>
        }
        @if (nothing()) {
          <p-message severity="warn">{{ 'assets.bulk.nothing' | t }}</p-message>
        }
        <div class="form-actions">
          <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="closed.emit()" />
          <p-button type="submit" [label]="'assets.bulk.applyTo' | t: { n: count() }" icon="pi pi-check" [loading]="busy()" data-testid="bulk-apply" />
        </div>
      </form>
    </p-dialog>
  `,
  styles: `
    .rows {
      display: grid;
      grid-template-columns: auto minmax(7rem, max-content) 1fr;
      gap: 0.5rem 0.75rem;
      align-items: center;
    }
    .pre {
      white-space: pre-line;
    }
  `,
})
export class BulkEditDialogComponent {
  private readonly catalog = inject(Catalog);
  private readonly i18n = inject(I18n);

  readonly count = input.required<number>();
  readonly fields = input<EffectiveField[]>([]);
  readonly statuses = input<{ label: string; value: string }[]>([]);
  readonly busy = input(false);
  readonly error = input<string | null>(null);
  readonly apply = output<BulkEditResult>();
  readonly closed = output<void>();

  protected readonly ownerField = OWNER_FIELD;
  protected readonly orgUnits = computed(() => this.catalog.orgUnits());
  protected readonly criticalities = computed(() => {
    this.i18n.lang();
    return CRITICALITIES.map((c) => ({ label: this.i18n.criticality(c), value: c }));
  });
  protected readonly fieldOptions = computed(() => this.fields().map((f) => ({ label: fieldLabel(f), value: f.name })));
  protected readonly tagSuggestions = signal<string[]>([]);
  protected readonly attrName = signal<string | null>(null);
  protected readonly attrField = computed(() => this.fields().find((f) => f.name === this.attrName()) ?? null);
  protected readonly attrError = signal<string | null>(null);
  protected readonly nothing = signal(false);

  protected statusOn = false;
  protected status: string | null = null;
  protected ownerOn = false;
  protected owner: string | null = null;
  protected orgOn = false;
  protected orgUnit: string | null = null;
  protected critOn = false;
  protected criticality: string | null = null;
  protected addTags: string[] = [];
  protected removeTags: string[] = [];
  protected attrValue: unknown = null;
  protected reason = '';

  protected label(f: EffectiveField): string {
    return fieldLabel(f);
  }

  protected selectField(name: string | null): void {
    this.attrName.set(name);
    const f = this.fields().find((x) => x.name === name);
    this.attrValue = f?.many ? [] : null;
    this.attrError.set(null);
  }

  protected searchTags(event: AutoCompleteCompleteEvent): void {
    const q = (event.query ?? '').trim().toLowerCase();
    const names = this.catalog.tags().map((t) => t.name);
    const matches = names.filter((n) => n.toLowerCase().includes(q));
    this.tagSuggestions.set(q && !names.some((n) => n.toLowerCase() === q) ? [event.query.trim(), ...matches] : matches);
  }

  protected submit(): void {
    const patch: AssetPatch = {};
    if (this.statusOn && this.status) patch.status = this.status;
    if (this.ownerOn) patch.owner_id = this.owner || null;
    if (this.orgOn) patch.org_unit_id = this.orgUnit || null;
    if (this.critOn) patch.criticality = this.criticality || null;
    const f = this.attrField();
    if (f) {
      const value = normalizeValue(f, this.attrValue);
      const err = value === null ? null : validateFieldValue({ ...f, required: false }, value);
      if (err) {
        this.attrError.set(this.i18n.t(`validation.${err.key}`, err.params));
        return;
      }
      if (value === null && f.required) {
        this.attrError.set(this.i18n.t('validation.required'));
        return;
      }
      patch.attributes = { [f.name]: value };
    }
    this.attrError.set(null);
    const addTags = this.addTags.map((t) => t.trim()).filter(Boolean);
    const removeTags = this.removeTags.map((t) => t.trim()).filter(Boolean);
    if (!Object.keys(patch).length && !addTags.length && !removeTags.length) {
      this.nothing.set(true);
      return;
    }
    this.nothing.set(false);
    this.apply.emit({ patch, addTags, removeTags, reason: this.reason.trim() });
  }
}
