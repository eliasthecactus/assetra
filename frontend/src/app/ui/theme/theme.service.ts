import { DOCUMENT } from '@angular/common';
import { computed, effect, inject, Injectable, signal } from '@angular/core';

export type ThemeMode = 'light' | 'dark' | 'system';
export const DARK_CLASS = 'app-dark';
const STORAGE_KEY = 'assetra.theme';

/** Light/dark mode; `system` follows `prefers-color-scheme`. */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  private readonly document = inject(DOCUMENT);
  private readonly media = globalThis.matchMedia?.('(prefers-color-scheme: dark)');
  private readonly systemDark = signal(this.media?.matches ?? false);

  readonly mode = signal<ThemeMode>(this.stored());
  readonly dark = computed(() => (this.mode() === 'system' ? this.systemDark() : this.mode() === 'dark'));

  constructor() {
    this.media?.addEventListener('change', (e) => this.systemDark.set(e.matches));
    effect(() => {
      this.document.documentElement.classList.toggle(DARK_CLASS, this.dark());
      globalThis.localStorage?.setItem(STORAGE_KEY, this.mode());
    });
  }

  private stored(): ThemeMode {
    const v = globalThis.localStorage?.getItem(STORAGE_KEY);
    return v === 'light' || v === 'dark' || v === 'system' ? v : 'system';
  }

  toggle(): void {
    this.mode.set(this.dark() ? 'light' : 'dark');
  }
}
