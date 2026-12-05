import { isAuthSourceId, isRoleKey, isTenantGuid, suggestAuthSourceId } from './identifiers';

describe('role keys (server rule ^[a-z][a-z0-9_]{1,62}$)', () => {
  it('accepts lowercase keys with digits and underscores', () => {
    expect(isRoleKey('auditor')).toBe(true);
    expect(isRoleKey('it_ops_2')).toBe(true);
    expect(isRoleKey('a' + 'b'.repeat(62))).toBe(true);
  });

  it('rejects hyphens, capitals, a leading digit, one character and more than 63 characters', () => {
    expect(isRoleKey('it-ops')).toBe(false);
    expect(isRoleKey('Auditor')).toBe(false);
    expect(isRoleKey('1st_level')).toBe(false);
    expect(isRoleKey('_ops')).toBe(false);
    expect(isRoleKey('a')).toBe(false);
    expect(isRoleKey('a' + 'b'.repeat(63))).toBe(false);
  });
});

describe('auth source ids (server rule ^[a-z][a-z0-9_-]{1,62}$, not "local")', () => {
  it('accepts hyphens and underscores', () => {
    expect(isAuthSourceId('entra-id')).toBe(true);
    expect(isAuthSourceId('corp_sso')).toBe(true);
  });

  it('rejects a leading digit or hyphen, one character, capitals and the reserved id', () => {
    expect(isAuthSourceId('1sso')).toBe(false);
    expect(isAuthSourceId('-sso')).toBe(false);
    expect(isAuthSourceId('s')).toBe(false);
    expect(isAuthSourceId('Entra')).toBe(false);
    expect(isAuthSourceId('local')).toBe(false);
  });

  it('suggests a valid id from the display name', () => {
    expect(suggestAuthSourceId('Entra ID (Contoso)')).toBe('entra-id-contoso');
    expect(suggestAuthSourceId('Zürich SSO')).toBe('zurich-sso');
    expect(suggestAuthSourceId('365 Login')).toBe('login');
    expect(isAuthSourceId(suggestAuthSourceId('Microsoft Entra ID'))).toBe(true);
    expect(suggestAuthSourceId('x'.repeat(80))).toHaveLength(63);
  });
});

describe('Entra tenant id', () => {
  it('accepts the Directory (tenant) ID GUID in any case', () => {
    expect(isTenantGuid('3f2504e0-4f89-11d3-9a0c-0305e82c3301')).toBe(true);
    expect(isTenantGuid(' 3F2504E0-4F89-11D3-9A0C-0305E82C3301 ')).toBe(true);
  });

  it('rejects domains and malformed values', () => {
    expect(isTenantGuid('contoso.onmicrosoft.com')).toBe(false);
    expect(isTenantGuid('common')).toBe(false);
    expect(isTenantGuid('3f2504e04f8911d39a0c0305e82c3301')).toBe(false);
    expect(isTenantGuid('')).toBe(false);
  });
});
