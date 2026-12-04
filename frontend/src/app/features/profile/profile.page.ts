import { Component, computed, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { TokensApi } from '../../api/auth.api';
import { Scope, Token, TokenCreate, TokenCreated } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { I18n, Lang, LANGS, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { TokenCreateDialogComponent } from '../../ui/tokens/token-create-dialog.component';
import { tokenState } from '../../ui/tokens/token-state';
import { ThemeMode, ThemeService } from '../../ui/theme/theme.service';
import { describeScope } from '../admin/scope';

/** Own identity, appearance (theme, language) and personal API tokens. */
@Component({
  selector: 'app-profile-page',
  imports: [FormsModule, ButtonModule, SelectModule, TableModule, TagModule, TranslatePipe, TokenCreateDialogComponent],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'profile.title' | t }}</h1></div>
      </header>

      @if (session.me(); as me) {
        <div class="grid">
          <div class="panel">
            <h2 class="panel-title">{{ 'profile.identity' | t }}</h2>
            <dl class="kv">
              <dt>{{ 'profile.displayName' | t }}</dt>
              <dd>{{ me.display_name }}</dd>
              <dt>{{ 'profile.username' | t }}</dt>
              <dd class="mono">{{ me.username || '–' }}</dd>
              <dt>{{ 'profile.email' | t }}</dt>
              <dd>{{ me.email || '–' }}</dd>
              <dt>{{ 'profile.authSource' | t }}</dt>
              <dd>{{ me.auth_source }}</dd>
              <dt>{{ 'profile.kind' | t }}</dt>
              <dd>{{ 'principalKind.' + me.kind | t }}</dd>
              @if (me.auth_source === 'local') {
                <dt>{{ 'profile.mfa' | t }}</dt>
                <dd>{{ (me.totp_enabled ? 'profile.totpOn' : 'profile.totpOff') | t }}</dd>
              }
              @if (me.is_break_glass) {
                <dt>{{ 'profile.breakGlass' | t }}</dt>
                <dd><p-tag severity="warn" [value]="'profile.breakGlassAccount' | t" /></dd>
              }
            </dl>
            <h3 class="sub">{{ 'profile.roles' | t }}</h3>
            <ul class="roles">
              @for (r of me.roles; track r.id) {
                <li>
                  <strong>{{ r.role_name }}</strong>
                  <span class="muted small"> · {{ scopeText(r.scope) || ('admin.scope.unrestricted' | t) }} · {{ r.source }}</span>
                </li>
              } @empty {
                <li class="muted">{{ 'profile.noRoles' | t }}</li>
              }
            </ul>
          </div>

          <div class="panel">
            <h2 class="panel-title">{{ 'profile.appearance' | t }}</h2>
            <div class="stack">
              <div class="field">
                <label for="profile-theme">{{ 'profile.theme' | t }}</label>
                <p-select
                  inputId="profile-theme"
                  [options]="themeOptions()"
                  optionLabel="label"
                  optionValue="value"
                  [ngModel]="theme.mode()"
                  (ngModelChange)="setTheme($event)"
                  [fluid]="true"
                />
              </div>
              <div class="field">
                <label for="profile-lang">{{ 'profile.language' | t }}</label>
                <p-select
                  inputId="profile-lang"
                  [options]="langs"
                  optionLabel="label"
                  optionValue="value"
                  [ngModel]="i18n.lang()"
                  (ngModelChange)="setLang($event)"
                  [fluid]="true"
                />
              </div>
            </div>
          </div>
        </div>

        @if (canTokens()) {
          <div class="panel stack">
            <div class="row">
              <h2 class="panel-title grow">{{ 'profile.tokens' | t }}</h2>
              <p-button icon="pi pi-key" [label]="'profile.newToken' | t" (onClick)="openDialog()" data-testid="token-new" />
            </div>
            <p class="muted small">{{ 'profile.tokensIntro' | t }}</p>
            <p-table [value]="tokens()" [loading]="loading()" styleClass="dense" dataKey="id">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'common.name' | t }}</th>
                  <th scope="col">{{ 'profile.prefix' | t }}</th>
                  <th scope="col">{{ 'profile.scopes' | t }}</th>
                  <th scope="col">{{ 'profile.created' | t }}</th>
                  <th scope="col">{{ 'profile.expires' | t }}</th>
                  <th scope="col">{{ 'profile.lastUsed' | t }}</th>
                  <th scope="col">{{ 'common.status' | t }}</th>
                  <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
                </tr>
              </ng-template>
              <ng-template #body let-tk>
                <tr>
                  <td>{{ tk.name }}</td>
                  <td class="mono">{{ tk.prefix }}…</td>
                  <td class="small mono">{{ tk.scopes.join(', ') }}</td>
                  <td class="small nowrap">{{ i18n.date(tk.created_at) }}</td>
                  <td class="small nowrap">{{ tk.expires_at ? i18n.date(tk.expires_at) : ('common.never' | t) }}</td>
                  <td class="small nowrap">{{ tk.last_used_at ? i18n.dateTime(tk.last_used_at) : ('common.never' | t) }}</td>
                  <td>
                    <p-tag
                      [severity]="state(tk) === 'active' ? 'success' : 'secondary'"
                      [value]="'profile.tokenState.' + state(tk) | t"
                    />
                  </td>
                  <td>
                    @if (state(tk) === 'active') {
                      <p-button
                        icon="pi pi-ban"
                        [text]="true"
                        size="small"
                        severity="danger"
                        [ariaLabel]="'profile.revokeNamed' | t: { name: tk.name }"
                        (onClick)="revoke(tk)"
                      />
                    }
                  </td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr><td colspan="8" class="empty">{{ 'profile.noTokens' | t }}</td></tr>
              </ng-template>
            </p-table>
          </div>
        }
      }
    </section>

    <app-token-create-dialog
      [(visible)]="dialogOpen"
      [(created)]="created"
      [permissions]="permissionKeys()"
      [busy]="busy()"
      [error]="error()"
      (create)="create($event)"
    />
  `,
  styles: `
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(20rem, 1fr));
      gap: 1rem;
      align-items: start;
    }
    .sub {
      margin: 1rem 0 0.4rem;
    }
    .roles {
      margin: 0;
      padding-left: 1.1rem;
    }
  `,
})
export class ProfilePage implements OnInit {
  protected readonly session = inject(Session);
  protected readonly i18n = inject(I18n);
  protected readonly theme = inject(ThemeService);
  private readonly tokensApi = inject(TokensApi);
  private readonly catalog = inject(Catalog);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);

  protected readonly langs = LANGS;
  protected readonly tokens = signal<Token[]>([]);
  protected readonly loading = signal(false);
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly dialogOpen = signal(false);
  protected readonly created = signal<TokenCreated | null>(null);

  protected readonly canTokens = computed(() => this.session.has('tokens:manage'));
  protected readonly permissionKeys = computed(() => this.session.me()?.permissions ?? []);

  protected readonly themeOptions = computed(() => {
    this.i18n.lang();
    return (['system', 'light', 'dark'] as ThemeMode[]).map((value) => ({
      value,
      label: this.i18n.t(`profile.themes.${value}`),
    }));
  });

  ngOnInit(): void {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.catalog.loadOrgUnits().catch(() => undefined);
    if (this.canTokens()) void this.load();
  }

  private async load(): Promise<void> {
    this.loading.set(true);
    try {
      this.tokens.set((await this.tokensApi.list()).items);
    } catch {
      this.tokens.set([]);
    } finally {
      this.loading.set(false);
    }
  }

  protected scopeText(scope: Scope | null): string {
    return describeScope(scope, this.catalog, this.i18n);
  }

  protected state(t: Token): string {
    return tokenState(t);
  }

  protected setTheme(mode: ThemeMode): void {
    this.theme.mode.set(mode);
  }

  protected setLang(lang: Lang): void {
    this.i18n.setLang(lang);
  }

  protected openDialog(): void {
    this.created.set(null);
    this.error.set(null);
    this.dialogOpen.set(true);
  }

  protected async create(body: TokenCreate): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      const token = await this.tokensApi.create(body, { silent: true });
      this.created.set(token);
      await this.load();
    } catch (err) {
      const p = problemOf(err);
      this.error.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected revoke(token: Token): void {
    this.confirm.confirm({
      header: this.i18n.t('common.confirmTitle'),
      message: this.i18n.t('profile.revokeConfirm', { name: token.name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('profile.revoke'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.tokensApi.revoke(token.id);
          this.toast.add({ severity: 'success', summary: this.i18n.t('profile.revoked'), life: 3000 });
          await this.load();
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }
}
