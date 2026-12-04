import { Items, Token } from '../../api/models';

/** Accepts both `{items: T[]}` and a bare `T[]` list response. */
export function listItems<T>(res: Items<T> | T[]): T[] {
  return Array.isArray(res) ? res : (res.items ?? []);
}

export function tokenState(t: Token): 'revoked' | 'expired' | 'active' {
  if (t.revoked_at) return 'revoked';
  if (t.expires_at && new Date(t.expires_at).getTime() < Date.now()) return 'expired';
  return 'active';
}
