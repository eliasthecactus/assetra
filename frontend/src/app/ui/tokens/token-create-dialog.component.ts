import { Component, computed, input, model, output } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { TokenCreate, TokenCreated } from '../../api/models';
import { TranslatePipe } from '../../core/i18n/i18n.service';
import { CopyButtonComponent } from '../copy/copy-button.component';

/**
 * Dialog to create an API token. Emits the create body; the parent performs the API call and
 * passes the result back via `created`, after which the secret is shown exactly once.
 */
@Component({
  selector: 'app-token-create-dialog',
  imports: [
    FormsModule,
    ButtonModule,
    DialogModule,
    InputTextModule,
    MessageModule,
    MultiSelectModule,
    TranslatePipe,
    CopyButtonComponent,
  ],
  template: `
    <p-dialog
      [visible]="visible()"
      (visibleChange)="!$event && close()"
      [modal]="true"
      [header]="(created() ? 'profile.tokenCreatedTitle' : 'profile.newToken') | t"
      [style]="{ width: 'min(34rem, 95vw)' }"
    >
      @if (created(); as token) {
        <div class="stack">
          <p-message severity="warn" [text]="'profile.tokenOnce' | t" />
          <div class="secret-once">
            <code class="mono grow" data-testid="token-secret">{{ token.token }}</code>
            <app-copy-button [value]="token.token" />
          </div>
          <div class="form-actions">
            <p-button [label]="'common.close' | t" (onClick)="close()" />
          </div>
        </div>
      } @else {
        <form class="stack" (ngSubmit)="submit()" #f="ngForm">
          <div class="field">
            <label for="token-name" class="required">{{ 'common.name' | t }}</label>
            <input id="token-name" name="name" pInputText [(ngModel)]="name" required maxlength="100" [fluid]="true" />
          </div>
          <div class="field">
            <label for="token-scopes" class="required">{{ 'profile.scopes' | t }}</label>
            <p-multiselect
              inputId="token-scopes"
              name="scopes"
              [options]="permissionOptions()"
              [(ngModel)]="scopes"
              display="chip"
              [filter]="true"
              [placeholder]="'common.select' | t"
              appendTo="body"
              [fluid]="true"
            />
            <span class="help">{{ 'profile.scopesHelp' | t }}</span>
          </div>
          <div class="field">
            <label for="token-expiry" class="required">{{ 'profile.expiresInDays' | t }}</label>
            <input
              id="token-expiry"
              name="expires"
              type="number"
              pInputText
              min="1"
              max="365"
              step="1"
              [(ngModel)]="expiresInDays"
              required
            />
          </div>
          @if (error()) {
            <p-message severity="error" [text]="error()!" />
          }
          <div class="form-actions">
            <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="close()" />
            <p-button type="submit" [label]="'common.create' | t" [loading]="busy()" [disabled]="!valid()" />
          </div>
        </form>
      }
    </p-dialog>
  `,
})
export class TokenCreateDialogComponent {
  readonly visible = model(false);
  /** Permissions the token may be scoped to. */
  readonly permissions = input<string[]>([]);
  /** Set by the parent after a successful create; shows the secret once. */
  readonly created = model<TokenCreated | null>(null);
  /** Error message from the parent's API call. */
  readonly error = input<string | null>(null);
  readonly busy = input(false);
  readonly create = output<TokenCreate>();

  protected name = '';
  protected scopes: string[] = [];
  protected expiresInDays = 90;

  protected readonly permissionOptions = computed(() => [...this.permissions()].sort());

  protected valid(): boolean {
    const days = Number(this.expiresInDays);
    return this.name.trim().length > 0 && this.scopes.length > 0 && Number.isInteger(days) && days >= 1 && days <= 365;
  }

  protected submit(): void {
    if (!this.valid()) return;
    this.create.emit({ name: this.name.trim(), scopes: [...this.scopes], expires_in_days: Number(this.expiresInDays) });
  }

  protected close(): void {
    this.visible.set(false);
    this.created.set(null);
    this.name = '';
    this.scopes = [];
    this.expiresInDays = 90;
  }
}
