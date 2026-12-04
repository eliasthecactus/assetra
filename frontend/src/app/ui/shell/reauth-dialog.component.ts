import { Component, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { InputOtpModule } from 'primeng/inputotp';
import { MessageModule } from 'primeng/message';
import { PasswordModule } from 'primeng/password';
import { AuthApi } from '../../api/auth.api';
import { oidcReauthTarget, Reauth } from '../../core/auth/reauth.service';
import { Session } from '../../core/auth/session.service';
import { TranslatePipe } from '../../core/i18n/i18n.service';

/** Re-authentication prompt for `reauth-required` problems (local: password + TOTP; OIDC: redirect). */
@Component({
  selector: 'app-reauth-dialog',
  imports: [FormsModule, ButtonModule, DialogModule, InputOtpModule, MessageModule, PasswordModule, TranslatePipe],
  template: `
    <p-dialog
      [visible]="reauth.open()"
      (visibleChange)="!$event && cancel()"
      [modal]="true"
      [closable]="true"
      [header]="'reauth.title' | t"
      [style]="{ width: 'min(26rem, 95vw)' }"
    >
      <p class="muted">{{ 'reauth.explain' | t }}</p>
      @if (isLocal()) {
        <form class="stack" (ngSubmit)="submit()" data-testid="reauth-form">
          <div class="field">
            <label for="reauth-password">{{ 'login.password' | t }}</label>
            <p-password
              inputId="reauth-password"
              name="password"
              [(ngModel)]="password"
              [feedback]="false"
              [toggleMask]="true"
              autocomplete="current-password"
              [fluid]="true"
            />
          </div>
          <div class="field">
            <label for="reauth-code">{{ 'login.code' | t }}</label>
            <input
              id="reauth-code"
              name="code"
              class="p-inputtext"
              [(ngModel)]="code"
              inputmode="numeric"
              autocomplete="one-time-code"
              maxlength="6"
            />
          </div>
          @if (error()) {
            <p-message severity="error" [text]="error()! | t" />
          }
          <div class="form-actions">
            <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="cancel()" />
            <p-button type="submit" [label]="'reauth.confirm' | t" [loading]="busy()" />
          </div>
        </form>
      } @else {
        <div class="form-actions">
          <p-button [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="cancel()" />
          <p-button [label]="'reauth.continueWithIdp' | t" icon="pi pi-external-link" (onClick)="redirect()" />
        </div>
      }
    </p-dialog>
  `,
})
export class ReauthDialogComponent {
  protected readonly reauth = inject(Reauth);
  private readonly session = inject(Session);
  private readonly authApi = inject(AuthApi);
  private readonly router = inject(Router);

  protected password = '';
  protected code = '';
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  /** Prefer the problem's `auth_source`, else the session's. */
  private readonly authSource = computed(() => this.reauth.hint().authSource ?? this.session.me()?.auth_source ?? 'local');
  protected readonly isLocal = computed(() => this.authSource() === 'local');

  protected async submit(): Promise<void> {
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.authApi.reauth(this.password, this.code.trim());
      this.password = '';
      this.code = '';
      void this.session.ensureLoaded(true);
      this.reauth.finish(true);
    } catch {
      this.error.set('reauth.failed');
    } finally {
      this.busy.set(false);
    }
  }

  protected cancel(): void {
    this.password = '';
    this.code = '';
    this.error.set(null);
    this.reauth.finish(false);
  }

  protected redirect(): void {
    const hinted = this.reauth.hint().reauthUrl;
    const target =
      hinted && hinted.startsWith('/api/v1/auth/oidc/')
        ? oidcReauthTarget(hinted, this.router.url)
        : this.authApi.oidcLoginUrl(this.authSource(), this.router.url, true);
    window.location.assign(target);
  }
}
