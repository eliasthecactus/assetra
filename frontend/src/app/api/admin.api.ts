import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import {
  AdminSettings,
  AuditVerify,
  AuthSourceAdmin,
  AuthSourceTest,
  AuthSourceWrite,
  ChangeEvent,
  Items,
  ModuleAdmin,
  Page,
  PrincipalRef,
  Role,
  RoleAssignment,
  Scope,
  TagInfo,
  Token,
  TokenCreate,
  TokenCreated,
  TotpEnrolment,
  UserAdmin,
} from './models';

export interface AuditQuery {
  entity_type?: string | null;
  action?: string | null;
  actor_id?: string | null;
  asset_id?: string | null;
  severity?: string | null;
  from?: string | null;
  to?: string | null;
  cursor?: string | null;
  limit?: number;
}

@Injectable({ providedIn: 'root' })
export class AdminApi {
  private readonly http = inject(ApiHttp);

  settings(): Promise<AdminSettings> {
    return this.http.get('/admin/settings');
  }

  updateSettings(body: Partial<AdminSettings>, opts?: CallOptions): Promise<AdminSettings> {
    return this.http.patch('/admin/settings', body, opts);
  }

  authSources(): Promise<Items<AuthSourceAdmin>> {
    return this.http.get('/admin/auth-sources');
  }

  createAuthSource(body: AuthSourceWrite, opts?: CallOptions): Promise<AuthSourceAdmin> {
    return this.http.post('/admin/auth-sources', body, opts);
  }

  updateAuthSource(id: string, body: AuthSourceWrite, opts?: CallOptions): Promise<AuthSourceAdmin> {
    return this.http.patch(`/admin/auth-sources/${encodeURIComponent(id)}`, body, opts);
  }

  deleteAuthSource(id: string): Promise<unknown> {
    return this.http.delete(`/admin/auth-sources/${encodeURIComponent(id)}`);
  }

  testAuthSource(id: string, opts?: CallOptions): Promise<AuthSourceTest> {
    return this.http.post(`/admin/auth-sources/${encodeURIComponent(id)}/test`, {}, opts);
  }

  roles(opts?: CallOptions): Promise<Items<Role>> {
    return this.http.get('/admin/roles', undefined, opts);
  }

  createRole(body: Omit<Role, 'builtin'>, opts?: CallOptions): Promise<Role> {
    return this.http.post('/admin/roles', body, opts);
  }

  updateRole(key: string, body: Partial<Omit<Role, 'key' | 'builtin'>>, opts?: CallOptions): Promise<Role> {
    return this.http.patch(`/admin/roles/${encodeURIComponent(key)}`, body, opts);
  }

  deleteRole(key: string): Promise<unknown> {
    return this.http.delete(`/admin/roles/${encodeURIComponent(key)}`);
  }

  users(q: { q?: string | null; kind?: string | null; cursor?: string | null; limit?: number }): Promise<Page<UserAdmin>> {
    return this.http.get('/admin/users', q);
  }

  updateUser(id: string, body: { is_active?: boolean; is_break_glass?: boolean }, opts?: CallOptions): Promise<UserAdmin> {
    return this.http.patch(`/admin/users/${encodeURIComponent(id)}`, body, opts);
  }

  resetMfa(id: string): Promise<TotpEnrolment> {
    return this.http.post(`/admin/users/${encodeURIComponent(id)}/reset-mfa`, {});
  }

  userRoles(id: string): Promise<Items<RoleAssignment>> {
    return this.http.get(`/admin/users/${encodeURIComponent(id)}/roles`);
  }

  assignRole(id: string, roleKey: string, scope: Scope | null, opts?: CallOptions): Promise<RoleAssignment> {
    return this.http.post(`/admin/users/${encodeURIComponent(id)}/roles`, { role_key: roleKey, scope }, opts);
  }

  removeAssignment(assignmentId: string): Promise<unknown> {
    return this.http.delete(`/admin/role-assignments/${encodeURIComponent(assignmentId)}`);
  }

  serviceAccounts(): Promise<Items<PrincipalRef>> {
    return this.http.get('/admin/service-accounts');
  }

  createServiceAccount(displayName: string, opts?: CallOptions): Promise<PrincipalRef> {
    return this.http.post('/admin/service-accounts', { display_name: displayName }, opts);
  }

  serviceTokens(id: string): Promise<Items<Token>> {
    return this.http.get(`/admin/service-accounts/${encodeURIComponent(id)}/tokens`);
  }

  createServiceToken(id: string, body: TokenCreate, opts?: CallOptions): Promise<TokenCreated> {
    return this.http.post(`/admin/service-accounts/${encodeURIComponent(id)}/tokens`, body, opts);
  }

  revokeServiceToken(id: string, tokenId: string): Promise<unknown> {
    return this.http.delete(
      `/admin/service-accounts/${encodeURIComponent(id)}/tokens/${encodeURIComponent(tokenId)}`,
    );
  }

  modules(): Promise<Items<ModuleAdmin>> {
    return this.http.get('/admin/modules');
  }

  setModuleEnabled(id: string, enabled: boolean, opts?: CallOptions): Promise<ModuleAdmin> {
    return this.http.post(`/admin/modules/${encodeURIComponent(id)}/${enabled ? 'enable' : 'disable'}`, {}, opts);
  }

  audit(q: AuditQuery): Promise<Page<ChangeEvent>> {
    return this.http.get('/admin/audit', { ...q });
  }

  verifyAudit(opts?: CallOptions): Promise<AuditVerify> {
    return this.http.get('/admin/audit/verify', undefined, opts);
  }

  /** Tag management (`org:write`), used by the organisation admin page. */
  createTag(body: { name: string; colour?: string; scope?: string | null }, opts?: CallOptions): Promise<TagInfo> {
    return this.http.post('/tags', body, opts);
  }

  updateTag(id: string, body: { name?: string; colour?: string; scope?: string | null }, opts?: CallOptions): Promise<TagInfo> {
    return this.http.patch(`/tags/${encodeURIComponent(id)}`, body, opts);
  }

  deleteTag(id: string): Promise<unknown> {
    return this.http.delete(`/tags/${encodeURIComponent(id)}`);
  }

  auditExportUrl(format: 'json' | 'csv', from?: string | null, to?: string | null): string {
    return this.http.url('/admin/audit/export', { format, from, to });
  }
}
