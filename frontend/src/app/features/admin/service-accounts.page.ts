import { Component, inject, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { AdminApi } from '../../api/admin.api';
import { MetaApi } from '../../api/auth.api';
import { Items, PrincipalRef, Token, TokenCreate, TokenCreated } from '../../api/models';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { TokenCreateDialogComponent } from '../../ui/tokens/token-create-dialog.component';
import { listItems, tokenState } from '../../ui/tokens/token-state';

/** Service accounts and their API tokens (shown once on creation). */
@Component({
  selector: 'app-admin-service-accounts-page',
  imports: [FormsModule, ButtonModule, InputTextModule, TableModule, TagModule, TranslatePipe, TokenCreateDialogComponent],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.serviceAccounts.title' | t }}</h1></div>
      </header>
      <p class="muted">{{ 'admin.serviceAccounts.intro' | t }}</p>

      <form class="row" (ngSubmit)="create()">
        <label for="sa-name">{{ 'admin.serviceAccounts.newName' | t }}</label>
        <input id="sa-name" name="name" pInputText [(ngModel)]="newName" maxlength="100" />
        <p-button type="submit" icon="pi pi-plus" [label]="'common.create' | t" [disabled]="!newName.trim()" [loading]="busy()" />
      </form>

      <div class="layout">
        <div class="panel">
          <h2 class="panel-title">{{ 'admin.serviceAccounts.list' | t }}</h2>
          <ul class="accounts" role="list">
            @for (sa of accounts(); track sa.id) {
              <li>
                <button
                  type="button"
                  class="account"
                  [class.active]="selected()?.id === sa.id"
                  [attr.aria-pressed]="selected()?.id === sa.id"
                  (click)="select(sa)"
                >
                  <i class="pi pi-server" aria-hidden="true"></i>
                  <span>{{ sa.display_name }}</span>
                </button>
              </li>
            } @empty {
              <li class="muted small">{{ 'admin.serviceAccounts.empty' | t }}</li>
            }
          </ul>
        </div>

        <div class="panel stack">
          @if (selected(); as sa) {
            <div class="row">
              <h2 class="panel-title grow">{{ 'admin.serviceAccounts.tokensOf' | t: { name: sa.display_name } }}</h2>
              <p-button icon="pi pi-key" [label]="'profile.newToken' | t" (onClick)="openDialog()" />
            </div>
            <p-table [value]="tokens()" [loading]="tokensLoading()" styleClass="dense" dataKey="id">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'common.name' | t }}</th>
                  <th scope="col">{{ 'profile.prefix' | t }}</th>
                  <th scope="col">{{ 'profile.scopes' | t }}</th>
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
                        (onClick)="revoke(sa, tk)"
                      />
                    }
                  </td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr><td colspan="7" class="empty">{{ 'profile.noTokens' | t }}</td></tr>
              </ng-template>
            </p-table>
          } @else {
            <p class="muted empty">{{ 'admin.serviceAccounts.selectHint' | t }}</p>
          }
        </div>
      </div>
    </section>

    <app-token-create-dialog
      [(visible)]="dialogOpen"
      [(created)]="created"
      [permissions]="permissionKeys()"
      [busy]="tokenBusy()"
      [error]="tokenError()"
      (create)="createToken($event)"
    />
  `,
  styles: `
    .layout {
      display: grid;
      grid-template-columns: minmax(14rem, 1fr) 3fr;
      gap: 1rem;
      align-items: start;
    }
    @media (max-width: 900px) {
      .layout {
        grid-template-columns: 1fr;
      }
    }
    .accounts {
      list-style: none;
      margin: 0;
      padding: 0;
    }
    .account {
      display: flex;
      gap: 0.5rem;
      align-items: center;
      width: 100%;
      padding: 0.45rem 0.6rem;
      border: 0;
      border-radius: var(--app-radius);
      background: transparent;
      color: inherit;
      font: inherit;
      text-align: left;
      cursor: pointer;
      &:hover {
        background: var(--p-content-hover-background);
      }
      &.active {
        background: var(--p-highlight-background);
        color: var(--p-highlight-color);
      }
    }
  `,
})
export class ServiceAccountsPage implements OnInit {
  private readonly admin = inject(AdminApi);
  private readonly meta = inject(MetaApi);
  protected readonly i18n = inject(I18n);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);

  protected readonly accounts = signal<PrincipalRef[]>([]);
  protected readonly selected = signal<PrincipalRef | null>(null);
  protected readonly tokens = signal<Token[]>([]);
  protected readonly tokensLoading = signal(false);
  protected readonly permissionKeys = signal<string[]>([]);
  protected readonly busy = signal(false);
  protected readonly dialogOpen = signal(false);
  protected readonly created = signal<TokenCreated | null>(null);
  protected readonly tokenBusy = signal(false);
  protected readonly tokenError = signal<string | null>(null);
  protected newName = '';

  ngOnInit(): void {
    void this.loadAccounts();
    void this.meta
      .permissions()
      .then((r) => this.permissionKeys.set(r.items.map((p) => p.key)))
      .catch(() => undefined);
  }

  private async loadAccounts(): Promise<void> {
    try {
      const res = (await this.admin.serviceAccounts()) as Items<PrincipalRef> | PrincipalRef[];
      this.accounts.set(listItems(res).sort((a, b) => a.display_name.localeCompare(b.display_name)));
    } catch {
      this.accounts.set([]);
    }
  }

  protected state(t: Token): string {
    return tokenState(t);
  }

  protected async create(): Promise<void> {
    const name = this.newName.trim();
    if (!name) return;
    this.busy.set(true);
    try {
      const sa = await this.admin.createServiceAccount(name);
      this.newName = '';
      this.accounts.update((list) => [...list, sa].sort((a, b) => a.display_name.localeCompare(b.display_name)));
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.created'), life: 3000 });
      void this.select(sa);
    } catch {
      // Shown by the global error handler.
    } finally {
      this.busy.set(false);
    }
  }

  protected async select(sa: PrincipalRef): Promise<void> {
    this.selected.set(sa);
    this.tokens.set([]);
    this.tokensLoading.set(true);
    try {
      const res = (await this.admin.serviceTokens(sa.id)) as Items<Token> | Token[];
      if (this.selected()?.id === sa.id) this.tokens.set(listItems(res));
    } catch {
      this.tokens.set([]);
    } finally {
      this.tokensLoading.set(false);
    }
  }

  protected openDialog(): void {
    this.created.set(null);
    this.tokenError.set(null);
    this.dialogOpen.set(true);
  }

  protected async createToken(body: TokenCreate): Promise<void> {
    const sa = this.selected();
    if (!sa) return;
    this.tokenBusy.set(true);
    this.tokenError.set(null);
    try {
      const token = await this.admin.createServiceToken(sa.id, body, { silent: true });
      this.created.set(token);
      const { token: _secret, ...meta } = token;
      void _secret;
      this.tokens.update((list) => [meta, ...list]);
    } catch (err) {
      const p = problemOf(err);
      this.tokenError.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.tokenBusy.set(false);
    }
  }

  protected revoke(sa: PrincipalRef, token: Token): void {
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
          await this.admin.revokeServiceToken(sa.id, token.id);
          await this.select(sa);
        } catch {
          // Shown by the global error handler.
        }
      },
    });
  }
}
