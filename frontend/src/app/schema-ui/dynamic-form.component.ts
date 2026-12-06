import { Component, computed, inject, input, model } from '@angular/core';
import { AbstractControl, ReactiveFormsModule } from '@angular/forms';
import { EffectiveField } from '../api/models';
import { I18n, TranslatePipe } from '../core/i18n/i18n.service';
import { AttributesForm, fieldLabel, groupFields } from './attributes-form';
import { ConnectorHintComponent } from './connector-hint.component';
import { FieldInputComponent } from './field-input.component';
import { FieldListInputComponent } from './field-list-input.component';
import { FieldError } from './field-validation';

/**
 * Schema-driven attribute form: one editor per effective field, fields grouped into sections,
 * client validation (required, format, regex, min/max) plus server errors mapped by field name.
 */
@Component({
  selector: 'app-dynamic-form',
  imports: [ReactiveFormsModule, ConnectorHintComponent, FieldInputComponent, FieldListInputComponent, TranslatePipe],
  template: `
    <div [formGroup]="form()" class="stack">
      @for (group of groups(); track group.key) {
        <fieldset class="group">
          <legend>{{ group.label ?? ('fields.generalGroup' | t) }}</legend>
          <div class="form-grid">
            @for (f of group.fields; track f.name) {
              @let id = idPrefix() + f.name;
              @let ctrl = form().controls[f.name];
              @let error = errorText(f, ctrl);
              <div class="field" [class.wide]="wide(f)" [attr.data-field]="f.name">
                @if (f.many || f.type === 'money') {
                  <span class="label" [id]="id + '-label'" [class.required]="f.required">{{ label(f) }}</span>
                } @else {
                  <label [for]="id" [class.required]="f.required">{{ label(f) }}</label>
                }
                @if (ctrl?.disabled && redacted().includes(f.name)) {
                  <span class="redacted" [id]="id">
                    <i class="pi pi-eye-slash" aria-hidden="true"></i> {{ 'fields.redacted' | t }}
                  </span>
                } @else if (f.many) {
                  <app-field-list-input
                    [formControlName]="f.name"
                    [field]="f"
                    [inputId]="id"
                    [label]="label(f)"
                    [labelledBy]="id + '-label'"
                    [invalid]="!!error"
                    [describedBy]="describedBy(f, id, !!error)"
                  />
                } @else {
                  <app-field-input
                    [formControlName]="f.name"
                    [field]="f"
                    [inputId]="id"
                    [ariaLabel]="f.type === 'money' ? label(f) : null"
                    [invalid]="!!error"
                    [describedBy]="describedBy(f, id, !!error)"
                  />
                }
                @if (f.help) {
                  <span class="help" [id]="id + '-help'">{{ f.help }}</span>
                }
                @if (connectorHint(f, ctrl); as connector) {
                  <app-connector-hint
                    [field]="f.name"
                    [connector]="connector"
                    [hintId]="id + '-connector'"
                    [lock]="lockAfterSave().includes(f.name)"
                    (lockChange)="setLockAfterSave(f.name, $event)"
                  />
                }
                @if (error) {
                  <span class="error-text" [id]="id + '-error'" role="alert">{{ error }}</span>
                }
              </div>
            }
          </div>
        </fieldset>
      } @empty {
        <p class="muted">{{ 'fields.noFields' | t }}</p>
      }
    </div>
  `,
})
export class DynamicFormComponent {
  private readonly i18n = inject(I18n);

  readonly fields = input.required<EffectiveField[]>();
  readonly form = input.required<AttributesForm>();
  /** Server-side messages by attribute name (from a 422 problem). */
  readonly serverErrors = input<Record<string, string>>({});
  /** Show client validation errors of untouched fields too (after a submit attempt). */
  readonly submitted = input(false);
  readonly redacted = input<string[]>([]);
  readonly idPrefix = input('attr-');
  /** Connector name by attribute name, for fields whose current value a connector wrote (edit form only). */
  readonly connectorHints = input<Record<string, string>>({});
  /** Attribute names to lock against connectors after the save. */
  readonly lockAfterSave = model<string[]>([]);

  protected readonly groups = computed(() => groupFields(this.fields()));

  protected label(f: EffectiveField): string {
    return fieldLabel(f);
  }

  protected wide(f: EffectiveField): boolean {
    return f.type === 'text' || !!f.many || f.type === 'multi_enum';
  }

  /** Connector name when the hint applies: a connector wrote the value and may write it again. */
  protected connectorHint(f: EffectiveField, ctrl: AbstractControl | undefined): string | null {
    if (!ctrl || ctrl.disabled || f.source_of_truth === 'manual') return null;
    return this.connectorHints()[f.name] ?? null;
  }

  protected setLockAfterSave(name: string, lock: boolean): void {
    const rest = this.lockAfterSave().filter((n) => n !== name);
    this.lockAfterSave.set(lock ? [...rest, name] : rest);
  }

  protected describedBy(f: EffectiveField, id: string, hasError: boolean): string | null {
    const ids = [
      f.help ? `${id}-help` : null,
      this.connectorHint(f, this.form().controls[f.name]) ? `${id}-connector` : null,
      hasError ? `${id}-error` : null,
    ].filter(Boolean);
    return ids.length ? ids.join(' ') : null;
  }

  protected errorText(f: EffectiveField, ctrl: AbstractControl | undefined): string | null {
    const server = this.serverErrors()[f.name];
    if (server) return server;
    if (!ctrl || ctrl.disabled) return null;
    const err = ctrl.errors?.['field'] as FieldError | undefined;
    if (!err || !(ctrl.touched || ctrl.dirty || this.submitted())) return null;
    return this.i18n.t(`validation.${err.key}`, err.params);
  }
}
