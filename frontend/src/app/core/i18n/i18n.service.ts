import { DOCUMENT } from '@angular/common';
import { effect, inject, Injectable, Pipe, PipeTransform, signal } from '@angular/core';
import { PrimeNG } from 'primeng/config';
import { de } from './de';
import { en, Dictionary } from './en';

export type Lang = 'en' | 'de';
export const LANGS: { value: Lang; label: string }[] = [
  { value: 'en', label: 'English' },
  { value: 'de', label: 'Deutsch' },
];

const STORAGE_KEY = 'assetra.lang';
const DICTS: Record<Lang, Dictionary> = { en, de };

type Params = Record<string, string | number | null | undefined>;

function lookup(dict: Dictionary, key: string): string | undefined {
  let node: unknown = dict;
  for (const part of key.split('.')) {
    if (node === null || typeof node !== 'object') return undefined;
    node = (node as Record<string, unknown>)[part];
  }
  return typeof node === 'string' ? node : undefined;
}

function initialLang(): Lang {
  const stored = globalThis.localStorage?.getItem(STORAGE_KEY);
  if (stored === 'en' || stored === 'de') return stored;
  return globalThis.navigator?.language?.toLowerCase().startsWith('de') ? 'de' : 'en';
}

/** Runtime-switchable translations (English, German) for templates (`| t`) and code (`t()`). */
@Injectable({ providedIn: 'root' })
export class I18n {
  private readonly document = inject(DOCUMENT);
  private readonly primeng = inject(PrimeNG);
  readonly lang = signal<Lang>(initialLang());

  constructor() {
    effect(() => {
      const lang = this.lang();
      this.document.documentElement.lang = lang;
      globalThis.localStorage?.setItem(STORAGE_KEY, lang);
      this.primeng.setTranslation(DICTS[lang].primeng);
    });
  }

  setLang(lang: Lang): void {
    this.lang.set(lang);
  }

  /** Translate `key`; unknown keys fall back to English, then to the key itself. */
  t(key: string, params?: Params): string {
    const text = lookup(DICTS[this.lang()], key) ?? lookup(en, key) ?? key;
    if (!params) return text;
    return text.replace(/\{(\w+)\}/g, (_, name: string) => String(params[name] ?? ''));
  }

  /** Translate with a fallback for open-ended keys (statuses, module labels). */
  tOr(key: string, fallback: string, params?: Params): string {
    const text = lookup(DICTS[this.lang()], key) ?? lookup(en, key);
    return text === undefined ? fallback : this.t(key, params);
  }

  /** Human label for a lifecycle status key. */
  status(key: string | null | undefined): string {
    if (!key) return '';
    return this.tOr(`status.${key}`, key.replace(/_/g, ' '));
  }

  criticality(key: string | null | undefined): string {
    if (!key) return '';
    return this.tOr(`criticality.${key}`, key.replace(/_/g, ' '));
  }

  dateTime(iso: string | null | undefined): string {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleString(this.lang() === 'de' ? 'de-CH' : 'en-GB', {
      dateStyle: 'medium',
      timeStyle: 'short',
    });
  }

  date(iso: string | null | undefined): string {
    if (!iso) return '';
    const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
    if (Number.isNaN(d.getTime())) return iso;
    return d.toLocaleDateString(this.lang() === 'de' ? 'de-CH' : 'en-GB', { dateStyle: 'medium' });
  }
}

/** `{{ 'assets.title' | t }}`, `{{ 'x.y' | t: {n: 3} }}`; impure so a language switch re-renders. */
@Pipe({ name: 't', pure: false })
export class TranslatePipe implements PipeTransform {
  private readonly i18n = inject(I18n);

  transform(key: string, params?: Params): string {
    return this.i18n.t(key, params);
  }
}
