import { Component, computed, forwardRef, inject, input, signal } from '@angular/core';
import { ControlValueAccessor, FormsModule, NG_VALUE_ACCESSOR } from '@angular/forms';
import { AutoCompleteCompleteEvent, AutoCompleteModule, AutoCompleteSelectEvent } from 'primeng/autocomplete';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TextareaModule } from 'primeng/textarea';
import { AssetsApi } from '../api/assets.api';
import { DirectoryApi } from '../api/directory.api';
import { FieldDef, FieldType, Money, PrincipalRef } from '../api/models';
import { I18n, TranslatePipe } from '../core/i18n/i18n.service';
import { RefCache } from './ref-cache.service';

interface RefOption {
  id: string;
  name: string;
  hint: string;
}

const TEXT_TYPES = new Set<FieldType>(['string', 'ip', 'cidr', 'mac', 'fqdn', 'url', 'email', 'semver', 'secret_ref']);
const MONO_TYPES = new Set<FieldType>(['ip', 'cidr', 'mac', 'fqdn', 'semver', 'secret_ref']);

/** Example values shown as placeholders (language neutral). */
const PLACEHOLDERS: Partial<Record<FieldType, string>> = {
  ip: '192.0.2.10',
  cidr: '198.51.100.0/24',
  mac: '00:1a:2b:3c:4d:5e',
  fqdn: 'host.example.com',
  url: 'https://example.com',
  email: 'name@example.com',
  semver: '1.2.3',
  secret_ref: 'kv/team/service/password',
};

/** `2026-12-03T10:15:00Z` → value of a `datetime-local` input in local time. */
export function isoToLocalInput(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** Local `datetime-local` value → ISO 8601 UTC (`null` when empty or invalid). */
export function localInputToIso(local: string): string | null {
  if (!local) return null;
  const d = new Date(local);
  return Number.isNaN(d.getTime()) ? null : d.toISOString().replace(/\.\d{3}Z$/, 'Z');
}

/**
 * Editor for one scalar value of a schema field; the model is the wire value
 * (`asset_ref` → asset id, `money` → `{amount, currency}`, `datetime` → ISO UTC, ...).
 */
@Component({
  selector: 'app-field-input',
  imports: [
    FormsModule,
    AutoCompleteModule,
    CheckboxModule,
    InputTextModule,
    MultiSelectModule,
    SelectModule,
    TextareaModule,
    TranslatePipe,
  ],
  providers: [{ provide: NG_VALUE_ACCESSOR, useExisting: forwardRef(() => FieldInputComponent), multi: true }],
  template: `
    @let f = field();
    @switch (kind()) {
      @case ('text') {
        <input
          pInputText
          [id]="inputId()"
          [type]="f.type === 'email' ? 'email' : f.type === 'url' ? 'url' : 'text'"
          [class.mono]="mono()"
          [value]="text()"
          [placeholder]="placeholder()"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [attr.aria-invalid]="invalid()"
          [attr.aria-required]="f.required || null"
          [attr.aria-describedby]="describedBy()"
          [attr.aria-label]="ariaLabel()"
          [attr.autocomplete]="'off'"
          [attr.spellcheck]="mono() ? false : null"
          (input)="setText($any($event.target).value)"
          (blur)="touched()"
          [fluid]="true"
        />
      }
      @case ('textarea') {
        <textarea
          pTextarea
          [id]="inputId()"
          rows="3"
          [autoResize]="true"
          [value]="text()"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [attr.aria-invalid]="invalid()"
          [attr.aria-required]="f.required || null"
          [attr.aria-describedby]="describedBy()"
          [attr.aria-label]="ariaLabel()"
          (input)="setText($any($event.target).value)"
          (blur)="touched()"
          [fluid]="true"
        ></textarea>
      }
      @case ('number') {
        <input
          pInputText
          type="number"
          [id]="inputId()"
          [attr.step]="f.type === 'int' ? 1 : 'any'"
          [attr.min]="f.min ?? null"
          [attr.max]="f.max ?? null"
          [attr.inputmode]="f.type === 'int' ? 'numeric' : 'decimal'"
          [value]="numberText()"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [attr.aria-invalid]="invalid()"
          [attr.aria-required]="f.required || null"
          [attr.aria-describedby]="describedBy()"
          [attr.aria-label]="ariaLabel()"
          (input)="setNumber($any($event.target).value)"
          (blur)="touched()"
          [fluid]="true"
        />
      }
      @case ('bool') {
        <div class="field-check">
          <p-checkbox
            [inputId]="inputId()"
            [binary]="true"
            [ngModel]="value() === true"
            (ngModelChange)="set($event)"
            [disabled]="disabled()"
            [invalid]="invalid()"
            [ariaLabel]="ariaLabel() ?? undefined"
            (onBlur)="touched()"
          />
          <span class="muted small" aria-hidden="true">{{ (value() === true ? 'common.yes' : value() === false ? 'common.no' : 'common.notSet') | t }}</span>
        </div>
      }
      @case ('date') {
        <input
          pInputText
          type="date"
          [id]="inputId()"
          [value]="text()"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [attr.aria-invalid]="invalid()"
          [attr.aria-required]="f.required || null"
          [attr.aria-describedby]="describedBy()"
          [attr.aria-label]="ariaLabel()"
          (input)="setText($any($event.target).value)"
          (blur)="touched()"
          [fluid]="true"
        />
      }
      @case ('datetime') {
        <input
          pInputText
          type="datetime-local"
          [id]="inputId()"
          [value]="localDateTime()"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [attr.aria-invalid]="invalid()"
          [attr.aria-required]="f.required || null"
          [attr.aria-describedby]="describedBy()"
          [attr.aria-label]="ariaLabel()"
          (input)="setDateTime($any($event.target).value)"
          (blur)="touched()"
          [fluid]="true"
        />
      }
      @case ('enum') {
        <p-select
          [inputId]="inputId()"
          [options]="f.values ?? []"
          [ngModel]="value()"
          (ngModelChange)="set($event ?? null)"
          [showClear]="!f.required"
          [filter]="(f.values?.length ?? 0) > 8"
          [placeholder]="'common.select' | t"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [ariaLabel]="ariaLabel() ?? undefined"
          (onBlur)="touched()"
          appendTo="body"
          [fluid]="true"
        />
      }
      @case ('multi_enum') {
        <p-multiselect
          [inputId]="inputId()"
          [options]="f.values ?? []"
          [ngModel]="arrayValue()"
          (ngModelChange)="set($event?.length ? $event : null)"
          display="chip"
          [filter]="(f.values?.length ?? 0) > 8"
          [placeholder]="'common.select' | t"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [ariaLabel]="ariaLabel() ?? undefined"
          (onBlur)="touched()"
          appendTo="body"
          [fluid]="true"
        />
      }
      @case ('money') {
        <div class="money" role="group" [attr.aria-describedby]="describedBy()" [attr.aria-label]="ariaLabel()">
          <input
            pInputText
            type="number"
            step="any"
            inputmode="decimal"
            [id]="inputId()"
            [attr.min]="f.min ?? null"
            [attr.max]="f.max ?? null"
            [value]="moneyAmount()"
            [disabled]="disabled()"
            [invalid]="invalid()"
            [attr.aria-invalid]="invalid()"
            [attr.aria-label]="'fields.amount' | t"
            (input)="setMoneyAmount($any($event.target).value)"
            (blur)="touched()"
          />
          <input
            pInputText
            class="currency mono"
            maxlength="3"
            [id]="inputId() + '-currency'"
            [value]="moneyCurrency()"
            placeholder="CHF"
            [disabled]="disabled()"
            [invalid]="invalid()"
            [attr.aria-invalid]="invalid()"
            [attr.aria-label]="'fields.currency' | t"
            (input)="setMoneyCurrency($any($event.target).value)"
            (blur)="touched()"
          />
        </div>
      }
      @case ('ref') {
        <p-autocomplete
          [inputId]="inputId()"
          [ngModel]="refOption()"
          [suggestions]="suggestions()"
          optionLabel="name"
          [forceSelection]="true"
          [dropdown]="true"
          [showClear]="true"
          [delay]="200"
          [minLength]="0"
          [placeholder]="(f.type === 'principal_ref' ? 'fields.searchPrincipal' : 'fields.searchAsset') | t"
          [disabled]="disabled()"
          [invalid]="invalid()"
          [ariaLabel]="ariaLabel() ?? undefined"
          (completeMethod)="search($event)"
          (onSelect)="selectRef($event)"
          (onClear)="set(null)"
          (onBlur)="touched()"
          appendTo="body"
          [fluid]="true"
        >
          <ng-template #item let-option>
            <div class="ref-option">
              <span>{{ option.name }}</span>
              <span class="muted small">{{ option.hint }}</span>
            </div>
          </ng-template>
        </p-autocomplete>
      }
    }
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .money {
      display: flex;
      gap: 0.4rem;
      input:first-child {
        flex: 1 1 auto;
        min-width: 0;
      }
      .currency {
        width: 4.5rem;
        text-transform: uppercase;
      }
    }
    .ref-option {
      display: flex;
      flex-direction: column;
    }
  `,
})
export class FieldInputComponent implements ControlValueAccessor {
  private readonly assets = inject(AssetsApi);
  private readonly directory = inject(DirectoryApi);
  private readonly refs = inject(RefCache);
  private readonly i18n = inject(I18n);

  readonly field = input.required<FieldDef>();
  readonly inputId = input.required<string>();
  readonly invalid = input(false);
  readonly describedBy = input<string | null>(null);
  /** Accessible name when no `<label for>` points at the input (list items). */
  readonly ariaLabel = input<string | null>(null);

  protected readonly value = signal<unknown>(null);
  protected readonly disabled = signal(false);
  protected readonly suggestions = signal<RefOption[]>([]);
  protected readonly refOption = signal<RefOption | null>(null);

  private onChange: (value: unknown) => void = () => undefined;
  private onTouched: () => void = () => undefined;
  private refSeq = 0;

  protected readonly kind = computed(() => {
    const t = this.field().type;
    if (TEXT_TYPES.has(t)) return 'text';
    if (t === 'text') return 'textarea';
    if (t === 'int' || t === 'decimal') return 'number';
    if (t === 'asset_ref' || t === 'principal_ref') return 'ref';
    return t;
  });
  protected readonly mono = computed(() => MONO_TYPES.has(this.field().type));
  protected readonly placeholder = computed(() => PLACEHOLDERS[this.field().type] ?? '');
  protected readonly text = computed(() => (typeof this.value() === 'string' ? (this.value() as string) : ''));
  protected readonly numberText = computed(() => (typeof this.value() === 'number' ? String(this.value()) : ''));
  protected readonly localDateTime = computed(() => isoToLocalInput(this.value() as string | null));
  protected readonly arrayValue = computed(() => (Array.isArray(this.value()) ? (this.value() as string[]) : []));
  protected readonly moneyAmount = computed(() => {
    const m = this.value() as Partial<Money> | null;
    return m && typeof m.amount === 'number' ? String(m.amount) : '';
  });
  protected readonly moneyCurrency = computed(() => (this.value() as Partial<Money> | null)?.currency ?? '');

  writeValue(value: unknown): void {
    this.value.set(value ?? null);
    if (this.kind() === 'ref') void this.resolveRef(value);
  }

  registerOnChange(fn: (value: unknown) => void): void {
    this.onChange = fn;
  }

  registerOnTouched(fn: () => void): void {
    this.onTouched = fn;
  }

  setDisabledState(disabled: boolean): void {
    this.disabled.set(disabled);
  }

  protected touched(): void {
    this.onTouched();
  }

  protected set(value: unknown): void {
    this.value.set(value);
    this.onChange(value);
  }

  protected setText(raw: string): void {
    this.set(raw === '' ? null : raw);
  }

  protected setNumber(raw: string): void {
    if (raw.trim() === '') {
      this.set(null);
      return;
    }
    const n = Number(raw);
    this.set(Number.isNaN(n) ? raw : n);
  }

  protected setDateTime(raw: string): void {
    this.set(localInputToIso(raw));
  }

  protected setMoneyAmount(raw: string): void {
    const current = (this.value() as Partial<Money> | null) ?? {};
    const amount = raw.trim() === '' ? null : Number(raw);
    this.set(this.money(amount, current.currency ?? ''));
  }

  protected setMoneyCurrency(raw: string): void {
    const current = (this.value() as Partial<Money> | null) ?? {};
    this.set(this.money(current.amount ?? null, raw.toUpperCase()));
  }

  private money(amount: number | null, currency: string): Money | null {
    if (amount === null && !currency) return null;
    return { amount: amount as number, currency };
  }

  protected async search(event: AutoCompleteCompleteEvent): Promise<void> {
    const q = (event.query ?? '').trim();
    const seq = ++this.refSeq;
    const field = this.field();
    try {
      let options: RefOption[];
      if (field.type === 'principal_ref') {
        const res = await this.directory.principals(q);
        options = res.items.map((p) => this.principalOption(p));
      } else {
        const res = await this.assets.list(
          { type: field.ref_type || null, q: q || null, sort: 'name', limit: 20 },
          { silent: true },
        );
        options = res.items.map((a) => ({ id: a.id, name: a.name, hint: `${a.type_name} · ${this.i18n.status(a.status)}` }));
        for (const a of res.items) this.refs.rememberAsset(a.id, a.name);
      }
      if (seq === this.refSeq) this.suggestions.set(options);
    } catch {
      if (seq === this.refSeq) this.suggestions.set([]);
    }
  }

  protected selectRef(event: AutoCompleteSelectEvent): void {
    const option = event.value as RefOption;
    this.refOption.set(option);
    this.set(option.id);
  }

  private principalOption(p: PrincipalRef): RefOption {
    this.refs.rememberPrincipal(p);
    return { id: p.id, name: p.display_name, hint: p.email ?? this.i18n.t(`principalKind.${p.kind}`) };
  }

  private async resolveRef(value: unknown): Promise<void> {
    if (typeof value !== 'string' || !value) {
      this.refOption.set(null);
      return;
    }
    if (this.refOption()?.id === value) return;
    this.refOption.set({ id: value, name: value, hint: '' });
    if (this.field().type === 'principal_ref') {
      const p = await this.refs.principal(value);
      if (p && this.value() === value) this.refOption.set(this.principalOption(p));
    } else {
      const name = await this.refs.assetName(value);
      if (this.value() === value) this.refOption.set({ id: value, name, hint: '' });
    }
  }
}
