import { AssetType, EffectiveField } from '../../api/models';
import { fieldLabel } from '../../schema-ui/attributes-form';

export interface ColumnDef {
  /** `type`, `status`, ... or `attr.<field>` */
  id: string;
  /** i18n key for core columns; plain label for attribute columns. */
  label: string;
  translate: boolean;
  /** Server-side sort key, if sortable. */
  sort?: string;
  field?: EffectiveField;
}

export const CORE_COLUMNS: ColumnDef[] = [
  { id: 'type', label: 'assets.col.type', translate: true, sort: 'type_key' },
  { id: 'status', label: 'assets.col.status', translate: true, sort: 'status' },
  { id: 'owner', label: 'assets.col.owner', translate: true },
  { id: 'org_unit', label: 'assets.col.orgUnit', translate: true },
  { id: 'location', label: 'assets.col.location', translate: true },
  { id: 'criticality', label: 'assets.col.criticality', translate: true, sort: 'criticality' },
  { id: 'tags', label: 'assets.col.tags', translate: true },
  { id: 'updated_at', label: 'assets.col.updatedAt', translate: true, sort: 'updated_at' },
  { id: 'created_at', label: 'assets.col.createdAt', translate: true, sort: 'created_at' },
  { id: 'stale', label: 'assets.col.stale', translate: true },
];

export const DEFAULT_COLUMNS = ['type', 'status', 'owner', 'criticality', 'updated_at'];

/**
 * Attribute fields offered as columns and filters: the selected type's effective fields, or
 * (without a type filter) the union over all enabled types, first definition wins.
 */
export function attributeFields(types: AssetType[], typeKey: string | null): EffectiveField[] {
  if (typeKey) {
    return types.find((t) => t.key === typeKey)?.effective_fields ?? [];
  }
  const seen = new Map<string, EffectiveField>();
  for (const t of types) {
    if (!t.enabled) continue;
    for (const f of t.effective_fields) if (!seen.has(f.name)) seen.set(f.name, f);
  }
  return [...seen.values()].sort((a, b) => fieldLabel(a).localeCompare(fieldLabel(b)));
}

export function attributeColumns(fields: EffectiveField[]): ColumnDef[] {
  return fields.map((f) => ({ id: `attr.${f.name}`, label: fieldLabel(f), translate: false, field: f }));
}

/** Resolves column ids to definitions; unknown attribute columns keep a plain label. */
export function resolveColumns(ids: string[], attrFields: EffectiveField[]): ColumnDef[] {
  const attrs = new Map(attributeColumns(attrFields).map((c) => [c.id, c]));
  const out: ColumnDef[] = [];
  for (const id of ids) {
    const core = CORE_COLUMNS.find((c) => c.id === id);
    if (core) out.push(core);
    else if (id.startsWith('attr.')) {
      out.push(
        attrs.get(id) ?? {
          id,
          label: id.slice(5),
          translate: false,
          field: { name: id.slice(5), type: 'string', inherited_from: '', custom: false },
        },
      );
    }
  }
  return out;
}
