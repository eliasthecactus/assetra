import { Injectable, signal } from '@angular/core';

/** What a `reauth-required` problem says about how to re-authenticate. */
export interface ReauthHint {
  /** `local` or the OIDC auth source id of the session. */
  authSource: string | null;
  /** `/api/v1/auth/reauth` (local) or `/api/v1/auth/oidc/<source>/login?reauth=1` (OIDC); null for API tokens. */
  reauthUrl: string | null;
}

/** Appends `next=<path>` to an OIDC re-auth URL (relative, same origin only). */
export function oidcReauthTarget(reauthUrl: string, next: string): string {
  const url = new URL(reauthUrl, 'http://placeholder.invalid');
  url.searchParams.set('reauth', '1');
  url.searchParams.set('next', next.startsWith('/') && !next.startsWith('//') ? next : '/');
  return `${url.pathname}${url.search}`;
}

/**
 * Coordinates the single re-authentication dialog (rendered by the shell). Concurrent
 * `reauth-required` failures share one prompt.
 */
@Injectable({ providedIn: 'root' })
export class Reauth {
  readonly open = signal(false);
  readonly hint = signal<ReauthHint>({ authSource: null, reauthUrl: null });
  private pending: Promise<boolean> | null = null;
  private resolve: ((ok: boolean) => void) | null = null;

  request(hint: ReauthHint = { authSource: null, reauthUrl: null }): Promise<boolean> {
    if (!this.pending) {
      const { promise, resolve } = Promise.withResolvers<boolean>();
      this.pending = promise;
      this.resolve = resolve;
      this.hint.set(hint);
      this.open.set(true);
    }
    return this.pending;
  }

  finish(ok: boolean): void {
    this.open.set(false);
    this.resolve?.(ok);
    this.pending = null;
    this.resolve = null;
  }
}
