/*
 * Client-side copies of the server's identifier rules (backend/assetra/api/schemas/auth.py), so the
 * forms reject exactly what the API would reject.
 */

/** Role key: 2 to 63 characters, lowercase letters, digits and `_`, starting with a letter. */
export const ROLE_KEY = /^[a-z][a-z0-9_]{1,62}$/;

/** Auth source id: 2 to 63 characters, lowercase letters, digits, `-` and `_`, starting with a letter; not `local`. */
export const AUTH_SOURCE_ID = /^[a-z][a-z0-9_-]{1,62}$/;

/** Directory (tenant) ID of a Microsoft Entra tenant: a GUID. */
export const TENANT_GUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function isRoleKey(value: string): boolean {
  return ROLE_KEY.test(value);
}

export function isAuthSourceId(value: string): boolean {
  return AUTH_SOURCE_ID.test(value) && value !== 'local';
}

export function isTenantGuid(value: string): boolean {
  return TENANT_GUID.test(value.trim());
}

/** Auth source id proposed from a display name (`Entra ID (Contoso)` → `entra-id-contoso`). */
export function suggestAuthSourceId(name: string): string {
  return name
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9_]+/g, '-')
    .replace(/^[^a-z]+/, '')
    .replace(/-+$/, '')
    .slice(0, 63)
    .replace(/-+$/, '');
}
