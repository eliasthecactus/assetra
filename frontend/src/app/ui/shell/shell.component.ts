import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { MenuItem } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MenuModule } from 'primeng/menu';
import { SelectModule } from 'primeng/select';
import { TooltipModule } from 'primeng/tooltip';
import { filter } from 'rxjs';
import { Session } from '../../core/auth/session.service';
import { I18n, LANGS, TranslatePipe } from '../../core/i18n/i18n.service';
import { ThemeService } from '../theme/theme.service';
import { CommandPaletteComponent } from './command-palette.component';
import { Navigation } from './nav';
import { ReauthDialogComponent } from './reauth-dialog.component';

@Component({
  selector: 'app-shell',
  imports: [
    RouterOutlet,
    RouterLink,
    RouterLinkActive,
    FormsModule,
    ButtonModule,
    MenuModule,
    SelectModule,
    TooltipModule,
    TranslatePipe,
    CommandPaletteComponent,
    ReauthDialogComponent,
  ],
  templateUrl: './shell.component.html',
  styleUrl: './shell.component.scss',
  host: { '(document:keydown)': 'onKey($event)' },
})
export class ShellComponent {
  protected readonly session = inject(Session);
  protected readonly i18n = inject(I18n);
  protected readonly theme = inject(ThemeService);
  private readonly nav = inject(Navigation);
  private readonly router = inject(Router);

  protected readonly langs = LANGS;
  protected readonly navOpen = signal(false);
  protected readonly paletteOpen = signal(false);

  protected readonly main = computed(() => this.nav.items().filter((i) => i.section === 'main'));
  protected readonly moduleItems = computed(() => this.nav.items().filter((i) => i.section === 'modules'));
  protected readonly admin = computed(() => this.nav.items().filter((i) => i.section === 'admin'));

  protected readonly userMenu = computed<MenuItem[]>(() => {
    this.i18n.lang();
    return [
      { label: this.i18n.t('nav.profile'), icon: 'pi pi-user', routerLink: '/profile' },
      { separator: true },
      { label: this.i18n.t('nav.logout'), icon: 'pi pi-sign-out', command: () => void this.session.logout() },
    ];
  });

  constructor() {
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd)).subscribe(() => this.navOpen.set(false));
  }

  protected onKey(event: KeyboardEvent): void {
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
      event.preventDefault();
      this.paletteOpen.set(true);
    }
  }
}
