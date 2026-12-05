import { TreeNode } from 'primeng/api';
import { AssetType, EffectiveField, FieldDef, FieldType } from '../../api/models';
import { iconClass } from '../../core/catalog.service';
import { isEmptyValue, validateFieldValue } from '../../schema-ui/field-validation';

/** Field, type and relation type keys: `^[a-z][a-z0-9_]{0,62}$`. */
export const KEY_PATTERN = /^[a-z][a-z0-9_]{0,62}$/;
/** Lifecycle status keys (server rule): at most 40 characters. */
export const STATUS_MAX_LENGTH = 40;
export const STATUS_PATTERN = /^[a-z][a-z0-9_]{0,39}$/;

/** Types whose value is a string and may carry a validation regex. */
export const REGEX_TYPES = new Set<FieldType>([
  'string',
  'text',
  'ip',
  'cidr',
  'mac',
  'fqdn',
  'url',
  'email',
  'semver',
  'secret_ref',
]);
/** Types that accept `min` / `max` (the server rejects them on every other type, money included). */
export const RANGE_TYPES = new Set<FieldType>(['int', 'decimal']);
export const ENUM_TYPES = new Set<FieldType>(['enum', 'multi_enum']);
export const NOTIFY_TYPES = new Set<FieldType>(['date', 'datetime']);

/** A field being edited in the designer: its name plus definition. */
export interface FieldDraft {
  name: string;
  def: FieldDef;
}

export function emptyDraft(): FieldDraft {
  return { name: '', def: { type: 'string', sensitivity: 'internal' } };
}

/** Field definitions record → ordered drafts. */
export function toDrafts(fields: Record<string, FieldDef> | null | undefined): FieldDraft[] {
  return Object.entries(fields ?? {}).map(([name, def]) => ({ name, def: { ...def } }));
}

/**
 * Removes options that do not apply to the field type and empty values, so the stored
 * definition stays minimal (e.g. `values` only for enums, `regex` only for string types).
 */
export function cleanFieldDef(def: FieldDef): FieldDef {
  const t = def.type;
  const out: FieldDef = { type: t };
  const text = (v: string | null | undefined) => (v && v.trim() ? v.trim() : undefined);
  const label = text(def.label);
  if (label) out.label = label;
  const help = text(def.help);
  if (help) out.help = help;
  if (def.required) out.required = true;
  if (def.unique) out.unique = true;
  if (def.many) out.many = true;
  if (!isEmptyValue(def.default)) out.default = def.default;
  if (REGEX_TYPES.has(t)) {
    const regex = text(def.regex);
    if (regex) out.regex = regex;
  }
  if (ENUM_TYPES.has(t)) out.values = (def.values ?? []).map((v) => v.trim()).filter(Boolean);
  if (t === 'asset_ref' && text(def.ref_type)) out.ref_type = text(def.ref_type);
  if (RANGE_TYPES.has(t)) {
    if (typeof def.min === 'number') out.min = def.min;
    if (typeof def.max === 'number') out.max = def.max;
  }
  out.sensitivity = def.sensitivity ?? 'internal';
  if (def.ai_excluded) out.ai_excluded = true;
  const sot = text(def.source_of_truth);
  if (sot) out.source_of_truth = sot;
  if (NOTIFY_TYPES.has(t) && typeof def.notify_before_days === 'number') out.notify_before_days = def.notify_before_days;
  const group = text(def.group);
  if (group) out.group = group;
  return out;
}

/** Ordered drafts → field definitions record (declaration order preserved). */
export function fromDrafts(drafts: FieldDraft[]): Record<string, FieldDef> {
  const out: Record<string, FieldDef> = {};
  for (const d of drafts) out[d.name] = cleanFieldDef(d.def);
  return out;
}

/** i18n key (below `types.err.`) of the problem with a new status key, or null when it is valid. */
export function statusProblem(status: string): 'statusTooLong' | 'statusPattern' | null {
  if (!status) return null;
  if (status.length > STATUS_MAX_LENGTH) return 'statusTooLong';
  return STATUS_PATTERN.test(status) ? null : 'statusPattern';
}

/** Validation messages (i18n keys below `types.err.`) per field option, empty when valid. */
export function validateDraft(draft: FieldDraft, takenNames: Iterable<string>): Record<string, string> {
  const errors: Record<string, string> = {};
  const def = draft.def;
  if (!KEY_PATTERN.test(draft.name)) errors['name'] = 'namePattern';
  else if (new Set(takenNames).has(draft.name)) errors['name'] = 'nameTaken';
  if (ENUM_TYPES.has(def.type)) {
    const values = (def.values ?? []).map((v) => v.trim()).filter(Boolean);
    if (!values.length) errors['values'] = 'valuesRequired';
    else if (new Set(values).size !== values.length) errors['values'] = 'valuesDuplicate';
  }
  if (REGEX_TYPES.has(def.type) && def.regex?.trim()) {
    try {
      new RegExp(def.regex.trim());
    } catch {
      errors['regex'] = 'regexInvalid';
    }
  }
  if (RANGE_TYPES.has(def.type) && typeof def.min === 'number' && typeof def.max === 'number' && def.min > def.max) {
    errors['max'] = 'minMax';
  }
  if (
    NOTIFY_TYPES.has(def.type) &&
    def.notify_before_days != null &&
    (!Number.isInteger(def.notify_before_days) || def.notify_before_days < 0)
  ) {
    errors['notify_before_days'] = 'notifyDays';
  }
  if (!isEmptyValue(def.default) && !errors['values'] && !errors['regex']) {
    const err = validateFieldValue({ ...cleanFieldDef(def), required: false }, def.default);
    if (err) errors['default'] = 'defaultInvalid';
  }
  return errors;
}

/** Drafts as effective fields for the form preview. */
export function draftsAsEffective(drafts: FieldDraft[], typeKey: string, custom: boolean): EffectiveField[] {
  return drafts
    .filter((d) => d.name)
    .map((d) => ({ ...cleanFieldDef(d.def), name: d.name, inherited_from: typeKey, custom }));
}

/** Types as a PrimeNG tree by lineage (roots = no or unknown parent; sorted by name). */
export function buildTypeTree(types: AssetType[]): TreeNode<AssetType>[] {
  const keys = new Set(types.map((t) => t.key));
  const children = new Map<string | null, AssetType[]>();
  for (const t of types) {
    const parent = t.parent_key && keys.has(t.parent_key) ? t.parent_key : null;
    children.set(parent, [...(children.get(parent) ?? []), t]);
  }
  const build = (parent: string | null): TreeNode<AssetType>[] =>
    (children.get(parent) ?? [])
      .sort((a, b) => a.name.localeCompare(b.name))
      .map((t) => {
        const kids = build(t.key);
        return {
          key: t.key,
          label: `${t.name} ${t.key}`,
          data: t,
          icon: iconClass(t.icon),
          children: kids,
          leaf: kids.length === 0,
          expanded: true,
          styleClass: t.enabled ? undefined : 'type-disabled',
        };
      });
  return build(null);
}

/** Finds a node by key in a tree. */
export function findNode<T>(nodes: TreeNode<T>[], key: string | null): TreeNode<T> | null {
  if (!key) return null;
  for (const n of nodes) {
    if (n.key === key) return n;
    const hit = findNode(n.children ?? [], key);
    if (hit) return hit;
  }
  return null;
}

/** Splits a 422 problem's field paths into per-field (`fields.<name>…`) and metadata messages. */
export function splitTypeErrors(errors: Record<string, string>): { meta: Record<string, string>; fields: Record<string, string> } {
  const meta: Record<string, string> = {};
  const fields: Record<string, string> = {};
  for (const [path, message] of Object.entries(errors)) {
    const parts = path.replace(/^body\./, '').split('.');
    if ((parts[0] === 'fields' || parts[0] === 'custom_fields') && parts[1]) {
      const prop = parts.slice(2).join('.');
      fields[parts[1]] = (fields[parts[1]] ? fields[parts[1]] + '; ' : '') + (prop ? `${prop}: ${message}` : message);
    } else {
      const key = parts[0] ?? '';
      meta[key] = meta[key] ? `${meta[key]}; ${message}` : message;
    }
  }
  return { meta, fields };
}
