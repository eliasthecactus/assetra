import { Component, computed, inject, input, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { PasswordModule } from 'primeng/password';
import { AuthApi } from '../../api/auth.api';
import { AuthSourcesPublic } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n, LANGS, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemOf } from '../../core/problem';
import { ThemeService } from '../../ui/theme/theme.service';

/** Only same-origin relative paths are accepted as post-login targets. */
export function safeNext(next: string | null | undefined): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return '/assets';
  if (next.startsWith('/login') || next.startsWith('/setup')) return '/assets';
  return next;
}

const KNOWN_ERRORS = new Set([
  'unknown_source',
  'discovery_failed',
  'state_mismatch',
  'token_exchange_failed',
  'invalid_id_token',
  'idp_error',
  'reauth_failed',
  'reauth_mismatch',
  'not_provisioned',
  'account_disabled',
]);

const PRESET_ICONS: Record<string, string> = {
  entra: 'pi pi-microsoft',
  keycloak: 'pi pi-key',
  authentik: 'pi pi-shield',
};

@Component({
  selector: 'app-login-page',
  imports: [FormsModule, ButtonModule, InputTextModule, MessageModule, PasswordModule, TranslatePipe],
  template: `
    <main class="auth-page">
      <section class="auth-card panel" aria-labelledby="login-title">
        <header class="auth-head">
          <span class="brand"><i class="pi pi-box" aria-hidden="true"></i> Assetra</span>
          <select
            class="lang p-inputtext"
            [attr.aria-label]="'shell.language' | t"
            [value]="i18n.lang()"
            (change)="i18n.setLang($any($event.target).value)"
          >
            @for (l of langs; track l.value) {
              <option [value]="l.value">{{ l.label }}</option>
            }
          </select>
        </header>
        <h1 id="login-title">{{ 'login.title' | t }}</h1>

        @if (idpError()) {
          <p-message severity="error" data-testid="login-idp-error">{{ idpError() }}</p-message>
        }

        @if (loading()) {
          <p class="muted">{{ 'common.loading' | t }}</p>
        } @else if (loadError()) {
          <p-message severity="error">{{ 'errors.network' | t }}</p-message>
          <p-button [label]="'common.retry' | t" icon="pi pi-refresh" (onClick)="load()" />
        } @else {
          @if (sources().length) {
            <div class="idps stack" role="group" [attr.aria-label]="'login.idpGroup' | t">
              @for (s of sources(); track s.id) {
                <a class="p-button p-component p-button-outlined idp" [href]="oidcUrl(s.id)" [attr.data-testid]="'login-idp-' + s.id">
                  <i [class]="icon(s.preset)" aria-hidden="true"></i>
                  <span>{{ 'login.signInWith' | t: { name: s.name } }}</span>
                </a>
              }
            </div>
          }

          @if (showLocalToggle()) {
            <button
              type="button"
              class="link-button"
              [attr.aria-expanded]="localOpen()"
              aria-controls="local-login"
              (click)="localOpen.set(!localOpen())"
            >
              {{ 'login.breakGlass' | t }}
            </button>
          }

          @if (localVisible()) {
            @if (sources().length && !showLocalToggle()) {
              <div class="divider" role="separator"><span>{{ 'login.or' | t }}</span></div>
            }
            <form id="local-login" class="stack" (ngSubmit)="submit()" data-testid="login-form">
              @if (showLocalToggle()) {
                <p class="muted small">{{ 'login.breakGlassHint' | t }}</p>
              }
              <div class="field">
                <label for="login-username">{{ 'login.username' | t }}</label>
                <input
                  pInputText
                  id="login-username"
                  name="username"
                  [(ngModel)]="username"
                  autocomplete="username"
                  required
                  [fluid]="true"
                />
              </div>
              <div class="field">
                <label for="login-password">{{ 'login.password' | t }}</label>
                <p-password
                  inputId="login-password"
                  name="password"
                  [(ngModel)]="password"
                  [feedback]="false"
                  [toggleMask]="true"
                  autocomplete="current-password"
                  [required]="true"
                  [fluid]="true"
                />
              </div>
              <div class="field">
                <label for="login-code">{{ 'login.code' | t }}</label>
                <input
                  pInputText
                  id="login-code"
                  name="code"
                  class="mono"
                  [(ngModel)]="code"
                  inputmode="numeric"
                  autocomplete="one-time-code"
                  maxlength="8"
                  pattern="[0-9 ]*"
                  required
                  aria-describedby="login-code-help"
                  [fluid]="true"
                />
                <span class="help" id="login-code-help">{{ 'login.codeHelp' | t }}</span>
              </div>
              @if (loginError()) {
                <p-message severity="error" data-testid="login-error">{{ loginError() }}</p-message>
              }
              <p-button
                type="submit"
                [label]="'login.submit' | t"
                icon="pi pi-sign-in"
                [loading]="busy()"
                [disabled]="!username || !password || !code"
                styleClass="w-full"
                data-testid="login-submit"
              />
            </form>
          }

          @if (!sources().length && localPolicy() === 'break_glass_only') {
            <p class="muted small">{{ 'login.noIdp' | t }}</p>
          }
        }
        <footer class="auth-foot">
          <button
            type="button"
            class="link-button small"
            (click)="theme.toggle()"
            [attr.aria-label]="(theme.dark() ? 'shell.lightMode' : 'shell.darkMode') | t"
          >
            <i [class]="theme.dark() ? 'pi pi-sun' : 'pi pi-moon'" aria-hidden="true"></i>
          </button>
        </footer>
      </section>
    </main>
  `,
  styles: `
    .idp {
      display: flex;
      justify-content: center;
      gap: 0.5rem;
      text-decoration: none;
    }
    .divider {
      display: flex;
      align-items: center;
      gap: 0.75rem;
      color: var(--p-text-muted-color);
      font-size: 0.85rem;
      &::before,
      &::after {
        content: '';
        flex: 1;
        border-top: 1px solid var(--p-content-border-color);
      }
    }
    :host ::ng-deep .w-full {
      width: 100%;
    }
  `,
})
export class LoginPage implements OnInit {
  private readonly authApi = inject(AuthApi);
  private readonly session = inject(Session);
  private readonly router = inject(Router);
  protected readonly i18n = inject(I18n);
  protected readonly theme = inject(ThemeService);

  /** Query params (router input binding). */
  readonly next = input<string | undefined>();
  /** `?error=<code>` from a failed OIDC round trip. */
  readonly error = input<string | undefined>();

  protected readonly langs = LANGS;
  protected readonly loading = signal(true);
  protected readonly loadError = signal(false);
  protected readonly busy = signal(false);
  protected readonly loginError = signal<string | null>(null);
  protected readonly config = signal<AuthSourcesPublic | null>(null);
  protected readonly localOpen = signal(false);

  protected username = '';
  protected password = '';
  protected code = '';

  protected readonly sources = computed(() => this.config()?.sources ?? []);
  protected readonly localPolicy = computed(() => this.config()?.local_login ?? 'all');
  /** With `break_glass_only` and at least one IdP, the local form is tucked away. */
  protected readonly showLocalToggle = computed(() => this.localPolicy() === 'break_glass_only' && this.sources().length > 0);
  protected readonly localVisible = computed(() => !this.showLocalToggle() || this.localOpen());

  protected readonly idpError = computed(() => {
    this.i18n.lang();
    const code = this.error();
    if (!code) return null;
    return KNOWN_ERRORS.has(code)
      ? this.i18n.t(`login.errors.${code}`)
      : this.i18n.t('login.errors.generic', { code: code.slice(0, 60) });
  });

  ngOnInit(): void {
    void this.load();
  }

  protected async load(): Promise<void> {
    this.loading.set(true);
    this.loadError.set(false);
    try {
      this.config.set(await this.authApi.sources());
    } catch {
      this.loadError.set(true);
    } finally {
      this.loading.set(false);
    }
  }

  protected icon(preset: string | null): string {
    return PRESET_ICONS[preset ?? ''] ?? 'pi pi-sign-in';
  }

  protected oidcUrl(sourceId: string): string {
    return this.authApi.oidcLoginUrl(sourceId, safeNext(this.next()));
  }

  protected async submit(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.loginError.set(null);
    try {
      const me = await this.authApi.login(this.username.trim(), this.password, this.code.replace(/\s/g, ''));
      this.password = '';
      this.code = '';
      await this.session.signedIn(me);
      await this.router.navigateByUrl(safeNext(this.next()));
    } catch (err) {
      const p = problemOf(err);
      this.code = '';
      if (p?.status === 429) this.loginError.set(this.i18n.t('login.locked'));
      else if (p?.status === 0) this.loginError.set(this.i18n.t('errors.network'));
      else this.loginError.set(this.i18n.t('login.failed'));
    } finally {
      this.busy.set(false);
    }
  }
}
