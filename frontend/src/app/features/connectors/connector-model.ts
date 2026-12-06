import { AssetType, ConnectorInstance, ConnectorKind, ConnectorMode, ConnectorPatch, ConnectorTarget, FieldType } from '../../api/models';
import { fieldLabel } from '../../schema-ui/attributes-form';

/** Field types whose values can be compared for uniqueness (server `UNIQUE_CAPABLE`): eligible for match rules. */
export const MATCHABLE_TYPES = new Set<FieldType>([
  'string',
  'int',
  'decimal',
  'date',
  'datetime',
  'enum',
  'ip',
  'cidr',
  'mac',
  'fqdn',
  'url',
  'email',
  'semver',
  'asset_ref',
  'principal_ref',
  'secret_ref',
]);

export interface MatchFieldOption {
  value: string;
  label: string;
}

/**
 * Keys a match rule of `target` may use: `name` or an effective attribute of the type whose field type supports
 * `unique` and is not `many` (contract "Connectors" → rules). Without type information (no `types:read`) the
 * target's writable fields and the keys already used are offered; the server validates.
 */
export function matchFieldOptions(target: ConnectorTarget, type: AssetType | undefined, used: string[][] = []): MatchFieldOption[] {
  const out = new Map<string, string>([['name', 'name']]);
  if (type) {
    for (const f of type.effective_fields) {
      if (!f.many && MATCHABLE_TYPES.has(f.type)) out.set(f.name, `${fieldLabel(f)} (${f.name})`);
    }
  } else {
    for (const f of target.fields) if (!['status', 'owner_id', 'org_unit_id', 'location_id', 'criticality'].includes(f)) out.set(f, f);
  }
  for (const rule of used) for (const k of rule) if (!out.has(k)) out.set(k, k);
  return [...out].map(([value, label]) => ({ value, label }));
}

/** Default match rules of every target of a kind. */
export function defaultMatchRules(kind: ConnectorKind): Record<string, string[][]> {
  return Object.fromEntries(kind.targets.map((t) => [t.type_key, t.match_rules.map((r) => [...r])]));
}

/** Client checks of a match rule set (1..4 distinct keys per rule); errors keyed `match_rules.<type>.<i>`. */
export function validateMatchRules(rules: Record<string, string[][]>): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const [type, list] of Object.entries(rules)) {
    list.forEach((rule, i) => {
      if (!rule.length) errors[`match_rules.${type}.${i}`] = 'matchRuleEmpty';
      else if (rule.length > 4) errors[`match_rules.${type}.${i}`] = 'matchRuleTooMany';
      else if (new Set(rule).size !== rule.length) errors[`match_rules.${type}.${i}`] = 'matchRuleDuplicate';
    });
  }
  return errors;
}

/** Editable settings of an instance besides config and secrets. */
export interface ConnectorDraft {
  name: string;
  description: string;
  enabled: boolean;
  mode: ConnectorMode;
  schedule: string | null;
  timezone: string;
  stale_after_runs: number | null;
  stale_guard_percent: number | null;
  timeout_seconds: number;
  /** null = kind defaults. */
  match_rules: Record<string, string[][]> | null;
}

export function draftOf(instance: ConnectorInstance): ConnectorDraft {
  return {
    name: instance.name,
    description: instance.description,
    enabled: instance.enabled,
    mode: instance.mode,
    schedule: instance.schedule,
    timezone: instance.timezone,
    stale_after_runs: instance.stale_after_runs,
    stale_guard_percent: instance.stale_guard_percent,
    timeout_seconds: instance.timeout_seconds,
    match_rules: instance.match_rules ? structuredClone(instance.match_rules) : null,
  };
}

/** Browser time zone (IANA), UTC when unknown. */
export function browserTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

export function newDraft(kind: ConnectorKind): ConnectorDraft {
  return {
    name: '',
    description: '',
    enabled: true,
    mode: 'apply',
    schedule: kind.default_schedule,
    timezone: browserTimeZone(),
    stale_after_runs: 3,
    stale_guard_percent: 50,
    timeout_seconds: kind.default_timeout_seconds,
    match_rules: null,
  };
}

const PLAIN_KEYS: (keyof ConnectorDraft)[] = [
  'name',
  'description',
  'enabled',
  'mode',
  'schedule',
  'timezone',
  'stale_after_runs',
  'stale_guard_percent',
  'timeout_seconds',
];

/**
 * PATCH body with only what changed: plain settings that differ, `match_rules` when changed, `config` (complete
 * object) when edited and `secrets` when one is set, replaced or cleared. Fields that need a re-authentication
 * (`config`, `secrets`, `match_rules`) are therefore only sent when they really change.
 */
export function buildPatch(
  instance: ConnectorInstance,
  draft: ConnectorDraft,
  config: Record<string, unknown> | null,
  secrets: Record<string, string | null>,
): ConnectorPatch {
  const before = draftOf(instance);
  const patch: Record<string, unknown> = {};
  for (const key of PLAIN_KEYS) {
    const value = key === 'name' || key === 'description' ? (draft[key] as string).trim() : draft[key];
    if (value !== before[key]) patch[key] = value;
  }
  if (JSON.stringify(draft.match_rules) !== JSON.stringify(before.match_rules)) patch['match_rules'] = draft.match_rules;
  if (config !== null) patch['config'] = config;
  if (Object.keys(secrets).length) patch['secrets'] = secrets;
  return patch as ConnectorPatch;
}
