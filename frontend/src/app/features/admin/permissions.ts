/**
 * Permission strings follow `<module>.<resource>:<action>` (core resources omit the module part). Roles may
 * also grant `*` (everything) and `<module>.*` (every permission of that module), see `backend/assetra/core/rbac.py`.
 */

/** `isms` for `isms:read`, `admin` for `admin.users:manage`, `assets` for `assets.*`. */
export function permissionModule(perm: string): string {
  return perm.split(':', 1)[0].split('.', 1)[0];
}

/** The module wildcard granting every permission of `module` (`isms.*`). */
export function moduleWildcard(module: string): string {
  return `${module}.*`;
}

/** `<module>.*`, but not `*` alone. */
export function isModuleWildcard(perm: string): boolean {
  return perm.length > 2 && perm.endsWith('.*') && !perm.slice(0, -2).includes('.') && !perm.includes(':');
}

/**
 * The module wildcard among `granted` that covers `perm` (server rule: `<module>.*` covers every
 * permission whose module part equals the module), or null. A wildcard does not cover itself.
 */
export function coveringWildcard(perm: string, granted: ReadonlySet<string>): string | null {
  if (isModuleWildcard(perm)) return null;
  const wildcard = moduleWildcard(permissionModule(perm));
  return granted.has(wildcard) ? wildcard : null;
}

/** Sorted, without individual permissions that a granted module wildcard already covers. */
export function normalizePermissions(perms: Iterable<string>): string[] {
  const set = new Set(perms);
  return [...set].filter((p) => !coveringWildcard(p, set)).sort();
}
