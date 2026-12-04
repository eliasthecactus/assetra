import { Component, computed, effect, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { FieldDef, Money } from '../api/models';
import { I18n, TranslatePipe } from '../core/i18n/i18n.service';
import { RefCache } from './ref-cache.service';

interface Item {
  text: string;
  link?: string[];
  href?: string;
}

/** Formats a CHF-style amount with Swiss grouping (`1'200.50`). */
export function formatMoney(m: Partial<Money> | null | undefined, lang: string): string {
  if (!m || typeof m.amount !== 'number') return '';
  const locale = lang === 'de' ? 'de-CH' : 'en-CH';
  const amount = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(m.amount);
  return m.currency ? `${m.currency} ${amount}` : amount;
}

/** Read-only rendering of an attribute value according to its field type. */
@Component({
  selector: 'app-field-value',
  imports: [RouterLink, TranslatePipe],
  template: `
    @if (redacted()) {
      <span class="redacted" [title]="'fields.redactedHint' | t">
        <i class="pi pi-eye-slash" aria-hidden="true"></i> {{ 'fields.redacted' | t }}
      </span>
    } @else if (items().length === 0) {
      <span class="muted" [attr.aria-label]="'common.notSet' | t">–</span>
    } @else {
      <span class="values" [class.mono]="mono()">
        @for (item of items(); track $index; let last = $last) {
          @if (item.link) {
            <a [routerLink]="item.link">{{ item.text }}</a>
          } @else if (item.href) {
            <a [href]="item.href" target="_blank" rel="noopener noreferrer">{{ item.text }}</a>
          } @else {
            <span [class.chip]="chips()">{{ item.text }}</span>
          }
          @if (!last && !chips()) {
            <span aria-hidden="true">, </span>
          }
        }
      </span>
    }
  `,
  styles: `
    .values {
      display: inline-flex;
      flex-wrap: wrap;
      gap: 0.25rem;
      align-items: baseline;
    }
    .chip {
      padding: 0 0.45rem;
      border-radius: 999px;
      background: var(--p-content-hover-background);
      border: 1px solid var(--p-content-border-color);
      font-size: 0.85rem;
    }
  `,
})
export class FieldValueComponent {
  private readonly i18n = inject(I18n);
  private readonly refs = inject(RefCache);

  readonly field = input.required<FieldDef>();
  readonly value = input<unknown>(null);
  readonly redacted = input(false);

  /** Resolved names of referenced assets/principals by id. */
  private readonly names = signal<Record<string, string>>({});

  protected readonly mono = computed(() =>
    ['ip', 'cidr', 'mac', 'fqdn', 'semver', 'secret_ref'].includes(this.field().type),
  );
  protected readonly chips = computed(() => this.field().type === 'multi_enum');

  private readonly rawItems = computed<unknown[]>(() => {
    const v = this.value();
    if (v === null || v === undefined || v === '') return [];
    if (this.field().many || this.field().type === 'multi_enum') return Array.isArray(v) ? v : [v];
    return [v];
  });

  protected readonly items = computed<Item[]>(() => {
    this.i18n.lang();
    const names = this.names();
    return this.rawItems().map((v) => this.format(v, names));
  });

  constructor() {
    effect(() => {
      const type = this.field().type;
      if (type !== 'asset_ref' && type !== 'principal_ref') return;
      for (const id of this.rawItems()) {
        if (typeof id !== 'string') continue;
        const done = (name: string) => this.names.update((n) => ({ ...n, [id]: name }));
        if (type === 'asset_ref') void this.refs.assetName(id).then(done);
        else void this.refs.principal(id).then((p) => done(p?.display_name ?? id));
      }
    });
  }

  private format(v: unknown, names: Record<string, string>): Item {
    const f = this.field();
    switch (f.type) {
      case 'bool':
        return { text: this.i18n.t(v === true ? 'common.yes' : 'common.no') };
      case 'date':
        return { text: this.i18n.date(String(v)) };
      case 'datetime':
        return { text: this.i18n.dateTime(String(v)) };
      case 'money':
        return { text: formatMoney(v as Money, this.i18n.lang()) };
      case 'int':
      case 'decimal':
        return { text: typeof v === 'number' ? v.toLocaleString(this.i18n.lang() === 'de' ? 'de-CH' : 'en-CH') : String(v) };
      case 'asset_ref':
        return { text: names[String(v)] ?? String(v), link: ['/assets', String(v)] };
      case 'principal_ref':
        return { text: names[String(v)] ?? String(v) };
      case 'url': {
        const s = String(v);
        return /^https?:\/\//i.test(s) ? { text: s, href: s } : { text: s };
      }
      case 'email':
        return { text: String(v), href: `mailto:${String(v)}` };
      default:
        return { text: typeof v === 'object' ? JSON.stringify(v) : String(v) };
    }
  }
}
