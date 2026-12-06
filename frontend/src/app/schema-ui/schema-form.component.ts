import { Component, computed, inject, input } from '@angular/core';
import { AbstractControl, FormArray, FormControl, FormGroup, ReactiveFormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TextareaModule } from 'primeng/textarea';
import { EffectiveField, SchemaNode } from '../api/models';
import { I18n, TranslatePipe } from '../core/i18n/i18n.service';
import { FieldError } from './field-validation';
import { FieldInputComponent } from './field-input.component';
import {
  enumLabel,
  isEnumArray,
  isObjectArray,
  joinPath,
  ScalarKind,
  scalarKind,
  SchemaFormModel,
  schemaLabel,
  SchemaSection,
  schemaSections,
  timeZones,
} from './json-schema';
import { ScheduleEditorComponent } from './schedule-editor.component';

function errorMessage(i18n: I18n, error: FieldError | undefined): string | null {
  if (!error) return null;
  return i18n.t(`validation.${error.key}`, error.params);
}

/** DOM id of a path (`endpoints.1.port` → `cfg-endpoints-1-port`). */
function domId(prefix: string, path: string): string {
  return `${prefix}${path.replace(/[^a-zA-Z0-9_-]+/g, '-')}`;
}

/** One property of a schema form (recursive for objects and arrays). */
@Component({
  selector: 'app-schema-field',
  imports: [
    ReactiveFormsModule,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    MultiSelectModule,
    SelectModule,
    TextareaModule,
    TranslatePipe,
    FieldInputComponent,
    ScheduleEditorComponent,
  ],
  template: `
    @let n = node();
    @let id = inputId();
    @let err = error();
    @let label = labelText();
    @if (model().revision() >= 0) {
      @if (n.type === 'object') {
        <fieldset class="group nested" [attr.data-path]="path()">
          <legend [class.required]="required()">{{ label }}</legend>
          @if (n.description) {
            <p class="help">{{ n.description }}</p>
          }
          @for (section of sections(); track $index) {
            @if (section.advanced) {
              <details class="advanced">
                <summary>{{ 'schemaForm.advanced' | t }}</summary>
                <div class="form-grid">
                  @for (p of section.properties; track p.key) {
                    <app-schema-field [model]="model()" [node]="p.node" [control]="child(p.key)" [path]="childPath(p.key)" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
                  }
                </div>
              </details>
            } @else {
              <div class="form-grid">
                @for (p of section.properties; track p.key) {
                  <app-schema-field [model]="model()" [node]="p.node" [control]="child(p.key)" [path]="childPath(p.key)" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
                }
              </div>
            }
          }
          @if (err) {
            <span class="error-text" role="alert">{{ err }}</span>
          }
        </fieldset>
      } @else if (n.type === 'array' && objectArray()) {
        <fieldset class="group array" [attr.data-path]="path()">
          <legend [class.required]="required()">{{ label }}</legend>
          @if (n.description) {
            <p class="help" [id]="id + '-help'">{{ n.description }}</p>
          }
          @for (item of items(); track item; let i = $index) {
            <div class="array-item" [attr.data-path]="childPath(i)" role="group" [attr.aria-label]="'fields.item' | t: { label: label, n: i + 1 }">
              <div class="item-head">
                <span class="muted small">{{ 'fields.item' | t: { label: label, n: i + 1 } }}</span>
                <p-button
                  icon="pi pi-trash"
                  [text]="true"
                  size="small"
                  severity="danger"
                  [ariaLabel]="'fields.removeItem' | t: { n: i + 1 }"
                  [disabled]="control().disabled"
                  (onClick)="model().removeItem(path(), i)"
                  [attr.data-testid]="'remove-' + childPath(i)"
                />
              </div>
              @for (section of itemSections(); track $index) {
                @if (section.advanced) {
                  <details class="advanced">
                    <summary>{{ 'schemaForm.advanced' | t }}</summary>
                    <div class="form-grid">
                      @for (p of section.properties; track p.key) {
                        <app-schema-field [model]="model()" [node]="p.node" [control]="itemChild(i, p.key)" [path]="childPath(i, p.key)" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
                      }
                    </div>
                  </details>
                } @else {
                  <div class="form-grid">
                    @for (p of section.properties; track p.key) {
                      <app-schema-field [model]="model()" [node]="p.node" [control]="itemChild(i, p.key)" [path]="childPath(i, p.key)" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
                    }
                  </div>
                }
              }
            </div>
          }
          <div>
            <p-button
              icon="pi pi-plus"
              [label]="'fields.addItem' | t"
              size="small"
              [outlined]="true"
              [disabled]="control().disabled || atMax()"
              (onClick)="model().addItem(path())"
              [attr.data-testid]="'add-' + path()"
            />
          </div>
          @if (err) {
            <span class="error-text" role="alert" [attr.data-error-for]="path()">{{ err }}</span>
          }
        </fieldset>
      } @else {
        <div class="field" [class.wide]="wide()" [attr.data-path]="path()">
          @if (kind() === 'boolean') {
            <div class="field-check">
              <p-checkbox [inputId]="id" [binary]="true" [formControl]="formControl()" [attr.aria-describedby]="describedBy()" />
              <label [for]="id" [class.required]="required()">{{ label }}</label>
            </div>
          } @else {
            @if (n.type === 'array' || kind() === 'cron') {
              <span class="label" [id]="id + '-label'" [class.required]="required()">{{ label }}</span>
            } @else {
              <label [for]="id" [class.required]="required()">{{ label }}</label>
            }
            @if (n.type === 'array') {
              @if (enumArray()) {
                <p-multiselect
                  [inputId]="id"
                  [options]="enumOptions(n.items!)"
                  optionLabel="label"
                  optionValue="value"
                  [formControl]="formControl()"
                  [ariaLabelledBy]="id + '-label'"
                  [invalid]="!!err"
                  display="chip"
                  appendTo="body"
                />
              } @else {
                <ul class="scalar-list" [attr.aria-labelledby]="id + '-label'">
                  @for (item of items(); track item; let i = $index) {
                    <li>
                      <input
                        pInputText
                        [type]="n.items?.type === 'integer' || n.items?.type === 'number' ? 'number' : 'text'"
                        [id]="id + '-' + i"
                        [formControl]="itemControl(i)"
                        [attr.aria-label]="'fields.item' | t: { label: label, n: i + 1 }"
                        [invalid]="!!itemError(i)"
                        [attr.placeholder]="placeholder(n.items!)"
                      />
                      <p-button icon="pi pi-times" [text]="true" size="small" [ariaLabel]="'fields.removeItem' | t: { n: i + 1 }" [disabled]="control().disabled" (onClick)="model().removeItem(path(), i)" />
                      @if (itemError(i); as ie) {
                        <span class="error-text" role="alert">{{ ie }}</span>
                      }
                    </li>
                  }
                </ul>
                <div>
                  <p-button icon="pi pi-plus" [label]="'fields.addItem' | t" size="small" [outlined]="true" [disabled]="control().disabled || atMax()" (onClick)="model().addItem(path())" [attr.data-testid]="'add-' + path()" />
                </div>
              }
            } @else {
              @switch (kind()) {
                @case ('select') {
                  <p-select
                    [inputId]="id"
                    [options]="enumOptions(n)"
                    optionLabel="label"
                    optionValue="value"
                    [formControl]="formControl()"
                    [showClear]="!required()"
                    [placeholder]="'common.select' | t"
                    [invalid]="!!err"
                    [ariaLabel]="label"
                    appendTo="body"
                  />
                }
                @case ('integer') {
                  <input pInputText type="number" step="1" [id]="id" [formControl]="formControl()" [invalid]="!!err" [attr.min]="n.minimum ?? null" [attr.max]="n.maximum ?? null" [attr.placeholder]="placeholder(n)" [attr.aria-describedby]="describedBy()" />
                }
                @case ('number') {
                  <input pInputText type="number" step="any" [id]="id" [formControl]="formControl()" [invalid]="!!err" [attr.min]="n.minimum ?? null" [attr.max]="n.maximum ?? null" [attr.placeholder]="placeholder(n)" [attr.aria-describedby]="describedBy()" />
                }
                @case ('textarea') {
                  <textarea pTextarea rows="4" [id]="id" [formControl]="formControl()" [invalid]="!!err" [attr.placeholder]="placeholder(n)" [attr.aria-describedby]="describedBy()"></textarea>
                }
                @case ('pem') {
                  <textarea pTextarea class="mono" rows="6" autocomplete="off" spellcheck="false" [id]="id" [formControl]="formControl()" [invalid]="!!err" [attr.aria-describedby]="describedBy()"></textarea>
                }
                @case ('password') {
                  <input pInputText type="password" autocomplete="new-password" [id]="id" [formControl]="formControl()" [invalid]="!!err" [attr.aria-describedby]="describedBy()" />
                }
                @case ('timezone') {
                  <p-select [inputId]="id" [options]="zones" [formControl]="formControl()" [filter]="true" [showClear]="!required()" [placeholder]="'common.select' | t" [invalid]="!!err" appendTo="body" />
                }
                @case ('asset-ref') {
                  <app-field-input [field]="assetField()" [inputId]="id" [formControl]="formControl()" [invalid]="!!err" [describedBy]="describedBy()" />
                }
                @case ('cron') {
                  <app-schedule-editor
                    [cron]="formControl().value"
                    (cronChange)="setCron($event)"
                    [allowManual]="!required()"
                    [showTimezone]="false"
                    [disabled]="control().disabled"
                    [idPrefix]="id + '-'"
                  />
                }
                @default {
                  <input pInputText type="text" [id]="id" [formControl]="formControl()" [invalid]="!!err" [attr.placeholder]="placeholder(n)" [attr.aria-describedby]="describedBy()" [attr.maxlength]="n.maxLength ?? null" />
                }
              }
            }
          }
          @if (n.description) {
            <span class="help" [id]="id + '-help'">{{ n.description }}</span>
          }
          @if (err) {
            <span class="error-text" [id]="id + '-error'" role="alert" [attr.data-error-for]="path()">{{ err }}</span>
          }
        </div>
      }
    }
  `,
  styles: `
    :host {
      display: contents;
    }
    fieldset.nested,
    fieldset.array {
      grid-column: 1 / -1;
      display: flex;
      flex-direction: column;
      gap: 0.6rem;
    }
    .array-item {
      border: 1px dashed var(--p-content-border-color);
      border-radius: var(--app-radius);
      padding: 0.5rem 0.75rem 0.75rem;
      display: flex;
      flex-direction: column;
      gap: 0.4rem;
    }
    .item-head {
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .scalar-list {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 0.3rem;
      li {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 0.3rem;
        input {
          flex: 1 1 12rem;
          width: auto;
        }
      }
    }
    details.advanced > summary {
      cursor: pointer;
      font-weight: 500;
      margin-bottom: 0.5rem;
    }
    .help {
      margin: 0;
    }
  `,
})
export class SchemaFieldComponent {
  private readonly i18n = inject(I18n);

  readonly model = input.required<SchemaFormModel>();
  readonly node = input.required<SchemaNode>();
  readonly control = input.required<AbstractControl>();
  readonly path = input.required<string>();
  readonly key = input.required<string>();
  readonly required = input(false);
  readonly idPrefix = input('sf-');

  protected readonly zones = timeZones();
  protected readonly kind = computed<ScalarKind>(() => scalarKind(this.node()));
  protected readonly labelText = computed(() => schemaLabel(this.key(), this.node()));
  protected readonly inputId = computed(() => domId(this.idPrefix(), this.path()));
  protected readonly sections = computed<SchemaSection[]>(() => schemaSections(this.node(), false));
  protected readonly itemSections = computed<SchemaSection[]>(() => schemaSections(this.node().items ?? { type: 'object' }, false));
  protected readonly objectArray = computed(() => isObjectArray(this.node()));
  protected readonly enumArray = computed(() => isEnumArray(this.node()));
  protected readonly wide = computed(() => {
    const k = this.kind();
    return this.node().type === 'array' || k === 'textarea' || k === 'pem' || k === 'cron';
  });
  protected readonly assetField = computed<EffectiveField>(() => {
    const types = this.node()['x-assetra-asset-types'] ?? [];
    return {
      name: this.key(),
      type: 'asset_ref',
      // One allowed type restricts the picker (subtypes included); with several the server checks the type.
      ref_type: types.length === 1 ? types[0] : null,
      inherited_from: '',
      custom: false,
    };
  });

  protected formControl(): FormControl {
    return this.control() as FormControl;
  }

  protected items(): AbstractControl[] {
    this.model().revision();
    return (this.control() as FormArray).controls;
  }

  protected atMax(): boolean {
    const max = this.node().maxItems;
    return max !== undefined && (this.control() as FormArray).length >= max;
  }

  protected child(key: string): AbstractControl {
    return (this.control() as FormGroup).controls[key];
  }

  protected itemChild(index: number, key: string): AbstractControl {
    return ((this.control() as FormArray).at(index) as FormGroup).controls[key];
  }

  protected itemControl(index: number): FormControl {
    return (this.control() as FormArray).at(index) as FormControl;
  }

  protected childPath(...parts: (string | number)[]): string {
    return parts.reduce<string>((acc, p) => joinPath(acc, p), this.path());
  }

  protected enumOptions(node: SchemaNode): { label: string; value: string }[] {
    return (node.enum ?? []).map((v) => ({ value: v, label: enumLabel(node, v) }));
  }

  protected placeholder(node: SchemaNode): string | null {
    const ex = node.examples?.[0];
    return ex === undefined || ex === null ? null : typeof ex === 'string' ? ex : JSON.stringify(ex);
  }

  /** Visible error: server message for this path, else the client check once touched or submitted. */
  protected error(): string | null {
    const model = this.model();
    const server = model.serverErrors()[this.path()];
    if (server) return server;
    const c = this.control();
    if (!(c.touched || model.submitted())) return null;
    return errorMessage(this.i18n, c.errors?.['schema'] as FieldError | undefined);
  }

  protected itemError(index: number): string | null {
    const model = this.model();
    const path = this.childPath(index);
    const server = model.serverErrors()[path];
    if (server) return server;
    const c = (this.control() as FormArray).at(index);
    if (!c || !(c.touched || model.submitted())) return null;
    return errorMessage(this.i18n, c.errors?.['schema'] as FieldError | undefined);
  }

  protected describedBy(): string | null {
    const id = this.inputId();
    const ids = [this.node().description ? `${id}-help` : null, this.error() ? `${id}-error` : null].filter(Boolean);
    return ids.length ? ids.join(' ') : null;
  }

  protected setCron(value: string | null): void {
    const c = this.formControl();
    c.setValue(value ?? '');
    c.markAsDirty();
    c.markAsTouched();
  }
}

/**
 * Generic form for a `SchemaNode` (contract section "Connector schema format"): top-level sections from
 * `x-assetra-group`, advanced properties collapsed, server errors mapped by request path. The caller owns the
 * `SchemaFormModel` (value, validation, server errors).
 */
@Component({
  selector: 'app-schema-form',
  imports: [SchemaFieldComponent, TranslatePipe],
  template: `
    @let m = model();
    <div class="schema-form stack" [attr.data-testid]="testId()">
      @for (section of sections(); track $index) {
        @if (section.advanced) {
          <details class="advanced" [attr.open]="advancedOpen() ? '' : null">
            <summary>{{ 'schemaForm.advanced' | t }}</summary>
            <div class="form-grid">
              @for (p of section.properties; track p.key) {
                <app-schema-field [model]="m" [node]="p.node" [control]="m.form.controls[p.key]" [path]="p.key" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
              }
            </div>
          </details>
        } @else if (section.group) {
          <fieldset class="group">
            <legend>{{ section.group }}</legend>
            <div class="form-grid">
              @for (p of section.properties; track p.key) {
                <app-schema-field [model]="m" [node]="p.node" [control]="m.form.controls[p.key]" [path]="p.key" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
              }
            </div>
          </fieldset>
        } @else {
          <div class="form-grid">
            @for (p of section.properties; track p.key) {
              <app-schema-field [model]="m" [node]="p.node" [control]="m.form.controls[p.key]" [path]="p.key" [key]="p.key" [required]="p.required" [idPrefix]="idPrefix()" />
            }
          </div>
        }
      } @empty {
        <p class="muted">{{ 'schemaForm.empty' | t }}</p>
      }
      @if (m.serverErrors()['']; as rootError) {
        <span class="error-text" role="alert">{{ rootError }}</span>
      }
    </div>
  `,
  styles: `
    details.advanced > summary {
      cursor: pointer;
      font-weight: 500;
      margin-bottom: 0.5rem;
    }
  `,
})
export class SchemaFormComponent {
  readonly model = input.required<SchemaFormModel>();
  readonly idPrefix = input('sf-');
  readonly testId = input('schema-form');
  /** Expand the advanced section initially (e.g. when it has errors). */
  readonly advancedOpen = input(false);

  protected readonly sections = computed(() => schemaSections(this.model().schema, true));
}
