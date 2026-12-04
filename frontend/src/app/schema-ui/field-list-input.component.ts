import { Component, computed, forwardRef, input, signal } from '@angular/core';
import { ControlValueAccessor, FormsModule, NG_VALUE_ACCESSOR } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { FieldDef } from '../api/models';
import { TranslatePipe } from '../core/i18n/i18n.service';
import { FieldInputComponent } from './field-input.component';

/** Editor for `many: true` fields: an ordered list of scalar editors with add/remove. */
@Component({
  selector: 'app-field-list-input',
  imports: [FormsModule, ButtonModule, FieldInputComponent, TranslatePipe],
  providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => FieldListInputComponent), multi: true }],
  template: `
    <ul class="list" [attr.aria-describedby]="describedBy()" [attr.aria-labelledby]="labelledBy()">
      @for (item of items(); track $index; let i = $index) {
        <li>
          <app-field-input
            class="grow"
            [field]="scalar()"
            [inputId]="inputId() + '-' + i"
            [ariaLabel]="('fields.item' | t: { label: label(), n: i + 1 })"
            [invalid]="invalid()"
            [ngModel]="item"
            (ngModelChange)="update(i, $event)"
            [disabled]="disabled()"
            (focusout)="onTouched()"
          />
          <p-button
            icon="pi pi-times"
            [text]="true"
            severity="secondary"
            [disabled]="disabled()"
            [ariaLabel]="'fields.removeItem' | t: { n: i + 1 }"
            (onClick)="remove(i)"
          />
        </li>
      }
    </ul>
    <p-button
      [id]="inputId()"
      icon="pi pi-plus"
      [label]="'fields.addItem' | t"
      size="small"
      [text]="true"
      [disabled]="disabled()"
      (onClick)="add()"
    />
  `,
  styles: `
    .list {
      list-style: none;
      margin: 0;
      padding: 0;
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
    }
    li {
      display: flex;
      align-items: center;
      gap: 0.25rem;
    }
    .list:empty {
      display: none;
    }
  `,
})
export class FieldListInputComponent implements ControlValueAccessor {
  readonly field = input.required<FieldDef>();
  readonly inputId = input.required<string>();
  readonly label = input('');
  readonly invalid = input(false);
  readonly describedBy = input<string | null>(null);
  readonly labelledBy = input<string | null>(null);

  protected readonly items = signal<unknown[]>([]);
  protected readonly disabled = signal(false);
  protected readonly scalar = computed<FieldDef>(() => ({ ...this.field(), many: false, required: false }));

  private onChange: (value: unknown[]) => void = () => undefined;
  protected onTouched: () => void = () => undefined;

  writeValue(value: unknown): void {
    this.items.set(Array.isArray(value) ? [...(value as unknown[])] : value == null ? [] : [value]);
  }

  registerOnChange(fn: (value: unknown[]) => void): void {
    this.onChange = fn;
  }

  registerOnTouched(fn: () => void): void {
    this.onTouched = fn;
  }

  setDisabledState(disabled: boolean): void {
    this.disabled.set(disabled);
  }

  protected update(index: number, value: unknown): void {
    const next = [...this.items()];
    next[index] = value;
    this.emit(next);
  }

  protected add(): void {
    this.emit([...this.items(), null]);
  }

  protected remove(index: number): void {
    this.emit(this.items().filter((_, i) => i !== index));
    this.onTouched();
  }

  private emit(next: unknown[]): void {
    this.items.set(next);
    this.onChange(next);
  }
}
