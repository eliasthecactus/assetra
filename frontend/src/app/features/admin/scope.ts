import { Scope } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { I18n } from '../../core/i18n/i18n.service';

export function emptyScope(): Scope {
  return { types: [], org_units: [], locations: [], tags: [] };
}

/** `null` when no dimension is restricted (= unrestricted). */
export function normalizeScope(scope: Scope | null | undefined): Scope | null {
  if (!scope) return null;
  const s: Scope = {
    types: [...(scope.types ?? [])],
    org_units: [...(scope.org_units ?? [])],
    locations: [...(scope.locations ?? [])],
    tags: [...(scope.tags ?? [])],
  };
  return s.types.length || s.org_units.length || s.locations.length || s.tags.length ? s : null;
}

/** Short human-readable summary of a scope (`''` = unrestricted). */
export function describeScope(scope: Scope | null | undefined, catalog: Catalog, i18n: I18n): string {
  const s = normalizeScope(scope);
  if (!s) return '';
  const parts: string[] = [];
  if (s.types.length) parts.push(`${i18n.t('admin.scope.types')}: ${s.types.map((k) => catalog.typeName(k)).join(', ')}`);
  if (s.org_units.length)
    parts.push(`${i18n.t('admin.scope.orgUnits')}: ${s.org_units.map((id) => catalog.orgUnitName(id) || id).join(', ')}`);
  if (s.locations.length) parts.push(`${i18n.t('admin.scope.locations')}: ${s.locations.length}`);
  if (s.tags.length) parts.push(`${i18n.t('admin.scope.tags')}: ${s.tags.join(', ')}`);
  return parts.join(' · ');
}
