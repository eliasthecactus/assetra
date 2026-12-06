import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import {
  AuthSourcesPublic,
  CronPreview,
  Items,
  Me,
  ModuleInfo,
  Permission,
  SetupConfig,
  SetupStatus,
  Token,
  TokenCreate,
  TokenCreated,
  TotpEnrolment,
} from './models';

@Injectable({ providedIn: 'root' })
export class SetupApi {
  private readonly http = inject(ApiHttp);

  status(): Promise<SetupStatus> {
    return this.http.get('/setup/status', undefined, { silent: true });
  }

  createAdmin(body: {
    setup_token: string;
    username: string;
    display_name: string;
    email?: string | null;
    password: string;
  }): Promise<TotpEnrolment> {
    return this.http.post('/setup/admin', body, { silent: true });
  }

  verifyAdmin(setupToken: string, code: string): Promise<Me> {
    return this.http.post('/setup/admin/verify', { setup_token: setupToken, code }, { silent: true });
  }

  config(): Promise<SetupConfig> {
    return this.http.get('/setup/config', undefined, { silent: true });
  }

  saveConfig(baseUrl: string, enabledModules: string[]): Promise<SetupConfig> {
    return this.http.put('/setup/config', { base_url: baseUrl, enabled_modules: enabledModules }, { silent: true });
  }

  complete(): Promise<{ stage: string }> {
    return this.http.post('/setup/complete', {}, { silent: true });
  }
}

@Injectable({ providedIn: 'root' })
export class AuthApi {
  private readonly http = inject(ApiHttp);

  sources(): Promise<AuthSourcesPublic> {
    return this.http.get('/auth/sources', undefined, { silent: true });
  }

  login(username: string, password: string, code: string): Promise<Me> {
    return this.http.post('/auth/login', { username, password, code }, { silent: true });
  }

  logout(): Promise<unknown> {
    return this.http.post('/auth/logout', {}, { silent: true });
  }

  reauth(password: string, code: string): Promise<unknown> {
    return this.http.post('/auth/reauth', { password, code }, { silent: true });
  }

  /** Browser navigation target for an OIDC login (or re-auth) round trip. */
  oidcLoginUrl(sourceId: string, next: string, reauth = false): string {
    return this.http.url(`/auth/oidc/${encodeURIComponent(sourceId)}/login`, { next, reauth: reauth ? 1 : null });
  }
}

@Injectable({ providedIn: 'root' })
export class MetaApi {
  private readonly http = inject(ApiHttp);

  me(opts?: CallOptions): Promise<Me> {
    return this.http.get('/meta/me', undefined, opts);
  }

  modules(): Promise<Items<ModuleInfo>> {
    return this.http.get('/meta/modules');
  }

  permissions(): Promise<Items<Permission>> {
    return this.http.get('/meta/permissions');
  }

  version(): Promise<{ version: string }> {
    return this.http.get('/meta/version', undefined, { silent: true });
  }

  /** Since 1.2: validates a cron expression and lists its next run times (UTC). */
  cron(expr: string, timezone = 'UTC', count = 5, opts?: CallOptions): Promise<CronPreview> {
    return this.http.get('/meta/cron', { expr, timezone, count }, opts);
  }
}

@Injectable({ providedIn: 'root' })
export class TokensApi {
  private readonly http = inject(ApiHttp);

  list(): Promise<Items<Token>> {
    return this.http.get('/tokens');
  }

  create(body: TokenCreate, opts?: CallOptions): Promise<TokenCreated> {
    return this.http.post('/tokens', body, opts);
  }

  revoke(id: string): Promise<unknown> {
    return this.http.delete(`/tokens/${encodeURIComponent(id)}`);
  }
}
