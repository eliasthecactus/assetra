import { Component, computed, effect, ElementRef, inject, model, signal, untracked, viewChild } from '@angular/core';
import { Router } from '@angular/router';
import { DialogModule } from 'primeng/dialog';
import { DirectoryApi } from '../../api/directory.api';
import { SearchHit } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { ThemeService } from '../theme/theme.service';
import { Navigation } from './nav';

interface PaletteEntry {
  id: string;
  label: string;
  hint: string;
  icon: string;
  group: 'actions' | 'pages' | 'assets';
  run: () => void;
}

/** Ctrl+K palette: search assets, jump to pages, run actions. Fully keyboard operable. */
@Component({
  selector: 'app-command-palette',
  imports: [DialogModule, TranslatePipe],
  template: `
    <p-dialog
      [visible]="visible()"
      (visibleChange)="visible.set($event)"
      [modal]="true"
      [dismissableMask]="true"
      [showHeader]="false"
      [style]="{ width: 'min(42rem, 95vw)' }"
      position="top"
      (onShow)="searchInput()?.nativeElement?.focus()"
      (onHide)="reset()"
      styleClass="palette-dialog"
    >
      <div class="palette">
        <div class="search">
          <i class="pi pi-search" aria-hidden="true"></i>
          <input
            #paletteInput
            type="text"
            role="combobox"
            aria-autocomplete="list"
            aria-controls="palette-list"
            [attr.aria-expanded]="entries().length > 0"
            [attr.aria-activedescendant]="entries().length ? 'palette-opt-' + active() : null"
            [attr.aria-label]="'palette.placeholder' | t"
            [placeholder]="'palette.placeholder' | t"
            [value]="query()"
            (input)="query.set($any($event.target).value)"
            (keydown)="onKey($event)"
            data-testid="palette-input"
          />
          @if (searching()) {
            <i class="pi pi-spin pi-spinner" aria-hidden="true"></i>
          }
        </div>
        <ul id="palette-list" role="listbox" [attr.aria-label]="'palette.results' | t">
          @for (e of entries(); track e.id; let i = $index) {
            @if (i === 0 || entries()[i - 1].group !== e.group) {
              <li role="presentation" class="group">{{ 'palette.' + e.group | t }}</li>
            }
            <li
              role="option"
              [id]="'palette-opt-' + i"
              [attr.aria-selected]="i === active()"
              [class.active]="i === active()"
              tabindex="-1"
              (mousemove)="active.set(i)"
              (click)="choose(e)"
              (keydown.enter)="choose(e)"
            >
              <i [class]="e.icon" aria-hidden="true"></i>
              <span class="grow">{{ e.label }}</span>
              <span class="muted small">{{ e.hint }}</span>
            </li>
          } @empty {
            <li class="empty" role="presentation">{{ 'palette.noResults' | t }}</li>
          }
        </ul>
        <div class="footer muted small">
          <span><kbd>↑</kbd><kbd>↓</kbd> {{ 'palette.navigate' | t }}</span>
          <span><kbd>Enter</kbd> {{ 'palette.open' | t }}</span>
          <span><kbd>Esc</kbd> {{ 'palette.close' | t }}</span>
        </div>
      </div>
    </p-dialog>
  `,
  styles: `
    .palette {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
      padding-top: 1rem;
    }
    .search {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      border-bottom: 1px solid var(--p-content-border-color);
      padding-bottom: 0.5rem;
      input {
        flex: 1;
        border: 0;
        background: transparent;
        color: inherit;
        font: inherit;
        font-size: 1.1rem;
        padding: 0.35rem;
      }
    }
    ul {
      list-style: none;
      margin: 0;
      padding: 0;
      max-height: 55vh;
      overflow-y: auto;
    }
    li[role='option'] {
      display: flex;
      align-items: center;
      gap: 0.6rem;
      padding: 0.45rem 0.6rem;
      border-radius: var(--app-radius);
      cursor: pointer;
      &.active {
        background: var(--p-highlight-background);
        color: var(--p-highlight-color);
      }
    }
    .group {
      font-size: 0.75rem;
      text-transform: uppercase;
      color: var(--p-text-muted-color);
      padding: 0.5rem 0.6rem 0.2rem;
    }
    .footer {
      display: flex;
      gap: 1rem;
      border-top: 1px solid var(--p-content-border-color);
      padding-top: 0.5rem;
    }
  `,
})
export class CommandPaletteComponent {
  private readonly router = inject(Router);
  private readonly directory = inject(DirectoryApi);
  private readonly session = inject(Session);
  private readonly i18n = inject(I18n);
  private readonly theme = inject(ThemeService);
  private readonly nav = inject(Navigation);

  readonly visible = model(false);
  protected readonly searchInput = viewChild<ElementRef<HTMLInputElement>>('paletteInput');
  protected readonly query = signal('');
  protected readonly active = signal(0);
  protected readonly searching = signal(false);
  private readonly hits = signal<SearchHit[]>([]);
  private searchSeq = 0;

  private readonly actions = computed<PaletteEntry[]>(() => {
    this.i18n.lang();
    const list: PaletteEntry[] = [];
    if (this.session.has('assets:write')) {
      list.push({
        id: 'act:new-asset',
        label: this.i18n.t('palette.newAsset'),
        hint: '',
        icon: 'pi pi-plus',
        group: 'actions',
        run: () => void this.router.navigateByUrl('/assets/new'),
      });
    }
    list.push(
      {
        id: 'act:theme',
        label: this.i18n.t('palette.toggleTheme'),
        hint: '',
        icon: 'pi pi-moon',
        group: 'actions',
        run: () => this.theme.toggle(),
      },
      {
        id: 'act:profile',
        label: this.i18n.t('nav.profile'),
        hint: '',
        icon: 'pi pi-user',
        group: 'actions',
        run: () => void this.router.navigateByUrl('/profile'),
      },
      {
        id: 'act:logout',
        label: this.i18n.t('nav.logout'),
        hint: '',
        icon: 'pi pi-sign-out',
        group: 'actions',
        run: () => void this.session.logout(),
      },
    );
    return list;
  });

  protected readonly entries = computed<PaletteEntry[]>(() => {
    const q = this.query().trim().toLowerCase();
    const match = (s: string) => !q || s.toLowerCase().includes(q);
    const actions = this.actions().filter((a) => match(a.label));
    const pages: PaletteEntry[] = this.nav
      .items()
      .filter((i) => match(i.label) || match(i.keywords ?? ''))
      .map((i) => ({
        id: `page:${i.route}`,
        label: i.label,
        hint: i.route,
        icon: i.icon,
        group: 'pages',
        run: () => void this.router.navigateByUrl(i.route),
      }));
    const assets: PaletteEntry[] = this.hits().map((h) => ({
      id: `asset:${h.id}`,
      label: h.name,
      hint: `${h.type_name} · ${this.i18n.status(h.status)}`,
      icon: 'pi pi-box',
      group: 'assets',
      run: () => void this.router.navigate(['/assets', h.id]),
    }));
    return [...assets, ...actions, ...pages];
  });

  constructor() {
    effect((onCleanup) => {
      const q = this.query().trim();
      untracked(() => this.active.set(0));
      if (q.length < 2 || !untracked(() => this.session.has('assets:read'))) {
        this.hits.set([]);
        return;
      }
      const seq = ++this.searchSeq;
      const timer = setTimeout(async () => {
        this.searching.set(true);
        try {
          const res = await this.directory.search(q, [], 8);
          if (seq === this.searchSeq) this.hits.set(res.items);
        } catch {
          if (seq === this.searchSeq) this.hits.set([]);
        } finally {
          if (seq === this.searchSeq) this.searching.set(false);
        }
      }, 180);
      onCleanup(() => clearTimeout(timer));
    });
  }

  protected onKey(event: KeyboardEvent): void {
    const count = this.entries().length;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      this.active.set(count ? (this.active() + 1) % count : 0);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      this.active.set(count ? (this.active() - 1 + count) % count : 0);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const entry = this.entries()[this.active()];
      if (entry) this.choose(entry);
    }
  }

  protected choose(entry: PaletteEntry): void {
    this.visible.set(false);
    entry.run();
  }

  protected reset(): void {
    this.query.set('');
    this.hits.set([]);
  }
}
