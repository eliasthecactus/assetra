import { AssetType } from '../../api/models';
import { fieldLabel } from '../../schema-ui/attributes-form';

/**
 * Core import targets (besides `attr.<field>`), in display order. `id` identifies existing assets for
 * `match_on=id` (upsert) and is never written.
 */
export const CORE_TARGETS = ['id', 'name', 'status', 'owner', 'org_unit', 'location', 'criticality', 'tags'] as const;

/** Header synonyms (normalized) for core targets, applied after exact and field-name matches. */
const SYNONYMS: Record<string, string> = {
  hostname: 'name',
  host: 'name',
  assetname: 'name',
  displayname: 'name',
  title: 'name',
  lifecyclestatus: 'status',
  lifecycle: 'status',
  state: 'status',
  owneremail: 'owner',
  ownerid: 'owner',
  ownermail: 'owner',
  ownedby: 'owner',
  orgunit: 'org_unit',
  organisationunit: 'org_unit',
  organizationunit: 'org_unit',
  orgunitname: 'org_unit',
  department: 'org_unit',
  ou: 'org_unit',
  site: 'location',
  locationname: 'location',
  crit: 'criticality',
  tag: 'tags',
  labels: 'tags',
};

/** Source columns that are never mapped to a target (export metadata). */
const IGNORED = new Set(['typekey', 'type', 'typename', 'version', 'createdat', 'updatedat', 'deletedat']);

export interface TargetOption {
  value: string;
  label: string;
  group: 'core' | 'attr';
}

/** `" Owner E-Mail "` → `owneremail` (case, spaces, `_`, `-` and `.` insensitive; BOM removed). */
export function normalizeHeader(header: string): string {
  return header
    .replace(/^\uFEFF/, '')
    .trim()
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '');
}

/** Header without an `attr.` / `attr_` / `attributes.` prefix, or `null` when it has none. */
function stripAttrPrefix(header: string): string | null {
  const m = /^\s*(?:attr|attribute|attributes)[._:\s-]+(.+)$/i.exec(header.replace(/^\uFEFF/, ''));
  return m ? m[1] : null;
}

/** Selectable targets for a type: skip, core fields, then `attr.<field>` of all effective fields. */
export function targetOptions(type: AssetType | null | undefined): TargetOption[] {
  const out: TargetOption[] = CORE_TARGETS.map((t) => ({ value: t, label: t, group: 'core' as const }));
  for (const f of type?.effective_fields ?? []) {
    out.push({ value: `attr.${f.name}`, label: `${fieldLabel(f)} (attr.${f.name})`, group: 'attr' });
  }
  return out;
}

/** Allowed `match_on` values for upserts: `id`, `name` and unique attributes. */
export function matchOnOptions(type: AssetType | null | undefined): string[] {
  return ['id', 'name', ...(type?.effective_fields ?? []).filter((f) => f.unique).map((f) => `attr.${f.name}`)];
}

/** Lookup table normalized alias → target; earlier entries win (exact > field name > label > synonym). */
function aliasTable(type: AssetType | null | undefined): Map<string, string> {
  const table = new Map<string, string>();
  const put = (alias: string, target: string) => {
    const key = normalizeHeader(alias);
    if (key && !table.has(key)) table.set(key, target);
  };
  for (const t of CORE_TARGETS) put(t, t);
  const fields = type?.effective_fields ?? [];
  for (const f of fields) put(f.name, `attr.${f.name}`);
  for (const f of fields) if (f.label) put(f.label, `attr.${f.name}`);
  for (const [alias, target] of Object.entries(SYNONYMS)) put(alias, target);
  return table;
}

/**
 * Proposes a target for every source column. Unknown and ignored columns map to `""` (skip);
 * a target is never used twice (the first column wins).
 */
export function autoMatch(headers: string[], type: AssetType | null | undefined): Record<string, string> {
  const table = aliasTable(type);
  const attrTargets = new Set((type?.effective_fields ?? []).map((f) => `attr.${f.name}`));
  const used = new Set<string>();
  const out: Record<string, string> = {};
  for (const header of headers) {
    out[header] = '';
    const stripped = stripAttrPrefix(header);
    let target: string | undefined;
    if (stripped !== null) {
      // An explicit attr prefix only matches attributes.
      const t = table.get(normalizeHeader(stripped));
      target = t && attrTargets.has(t) ? t : undefined;
    } else {
      const key = normalizeHeader(header);
      if (!IGNORED.has(key)) target = table.get(key);
    }
    if (target && !used.has(target)) {
      used.add(target);
      out[header] = target;
    }
  }
  return out;
}

/**
 * Parses up to `limit` CSV records (RFC 4180: comma separated, `"` quoting with `""` escapes,
 * quoted fields may contain commas and line breaks; CRLF or LF; leading BOM ignored).
 */
export function parseCsv(text: string, limit = Number.POSITIVE_INFINITY): string[][] {
  const src = text.replace(/^\uFEFF/, '');
  const records: string[][] = [];
  let record: string[] = [];
  let field = '';
  let quoted = false;
  let i = 0;
  const endRecord = () => {
    record.push(field);
    field = '';
    if (!(record.length === 1 && record[0] === '')) records.push(record);
    record = [];
  };
  while (i < src.length && records.length < limit) {
    const c = src[i];
    if (quoted) {
      if (c === '"') {
        if (src[i + 1] === '"') {
          field += '"';
          i += 2;
          continue;
        }
        quoted = false;
      } else {
        field += c;
      }
      i++;
      continue;
    }
    if (c === '"' && field === '') {
      quoted = true;
    } else if (c === ',') {
      record.push(field);
      field = '';
    } else if (c === '\r' && src[i + 1] === '\n') {
      endRecord();
      i++;
    } else if (c === '\n' || c === '\r') {
      endRecord();
    } else {
      field += c;
    }
    i++;
  }
  if (records.length < limit && (field !== '' || record.length)) endRecord();
  return records;
}

/** Column names of a CSV file (first record, trimmed; empty names dropped). */
export function parseCsvHeader(text: string): string[] {
  const [header] = parseCsv(text, 1);
  return (header ?? []).map((h) => h.trim()).filter((h) => h !== '');
}

/** Records of a JSON import file: an array of objects, or `{items: [...]}`. Throws on invalid input. */
export function parseJsonRecords(text: string): Record<string, unknown>[] {
  const data: unknown = JSON.parse(text.replace(/^\uFEFF/, ''));
  const list = Array.isArray(data)
    ? data
    : data && typeof data === 'object' && Array.isArray((data as { items?: unknown }).items)
      ? (data as { items: unknown[] }).items
      : null;
  if (!list || !list.every((r) => r !== null && typeof r === 'object' && !Array.isArray(r))) {
    throw new Error('expected an array of objects');
  }
  return list as Record<string, unknown>[];
}

/** Union of the keys of all JSON records, in order of first appearance. */
export function parseJsonKeys(text: string): string[] {
  const keys = new Set<string>();
  for (const record of parseJsonRecords(text)) for (const k of Object.keys(record)) keys.add(k);
  return [...keys];
}

/** Import format from the file name (`.json` → json, everything else csv). */
export function formatOf(fileName: string): 'csv' | 'json' {
  return /\.json$/i.test(fileName) ? 'json' : 'csv';
}
