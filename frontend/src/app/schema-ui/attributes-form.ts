import { FormControl, FormGroup } from '@angular/forms';
import { EffectiveField, FieldDef } from '../api/models';
import { Problem } from '../core/problem';
import { fieldValidator, isEmptyValue } from './field-validation';

/** One control per attribute; the control value is the wire value (list for `many` fields). */
export type AttributesForm = FormGroup<Record<string, FormControl<unknown>>>;

export interface AttributesFormOptions {
  /** Prefill empty fields with their `default` (create forms and previews). */
  useDefaults?: boolean;
  /** Attributes the server returned redacted: shown read-only and never sent back. */
  redacted?: string[];
}

function clone<T>(value: T): T {
  return value === undefined ? value : (JSON.parse(JSON.stringify(value)) as T);
}

export function initialValue(field: EffectiveField, values: Record<string, unknown>, useDefaults: boolean): unknown {
  const stored = values[field.name];
  if (stored !== undefined && stored !== null) return clone(stored);
  if (useDefaults && field.default !== undefined && field.default !== null) {
    const def = clone(field.default);
    return field.many && !Array.isArray(def) ? [def] : def;
  }
  return field.many ? [] : null;
}

export function buildAttributesForm(
  fields: EffectiveField[],
  values: Record<string, unknown> = {},
  opts: AttributesFormOptions = {},
): AttributesForm {
  const redacted = new Set(opts.redacted ?? []);
  const controls: Record<string, FormControl<unknown>> = {};
  for (const field of fields) {
    const control = new FormControl<unknown>(initialValue(field, values, !!opts.useDefaults), {
      validators: [fieldValidator(field)],
    });
    if (redacted.has(field.name)) control.disable({ emitEvent: false });
    controls[field.name] = control;
  }
  return new FormGroup(controls);
}

function normalizeScalar(field: FieldDef, value: unknown): unknown {
  if (typeof value === 'string') {
    const trimmed = field.type === 'text' ? value : value.trim();
    return trimmed.trim() === '' ? null : trimmed;
  }
  if (field.type === 'money' && value && typeof value === 'object') {
    const m = value as { amount?: unknown; currency?: unknown };
    const currency = typeof m.currency === 'string' ? m.currency.trim().toUpperCase() : '';
    if ((m.amount === null || m.amount === undefined) && !currency) return null;
    return { amount: m.amount ?? null, currency };
  }
  if (Array.isArray(value)) return value.length ? value : null;
  return value === undefined ? null : value;
}

/** Wire value as sent to the API: trimmed strings, `''`/`[]` → `null`, empty list items dropped. */
export function normalizeValue(field: FieldDef, value: unknown): unknown {
  if (field.many) {
    if (!Array.isArray(value)) return isEmptyValue(value) ? null : [normalizeScalar(field, value)];
    const items = value.map((v) => normalizeScalar(field, v)).filter((v) => !isEmptyValue(v));
    return items.length ? items : null;
  }
  return normalizeScalar(field, value);
}

function sameValue(a: unknown, b: unknown): boolean {
  return JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
}

/** Attributes for `POST /assets`: every non-empty enabled field. */
export function createAttributes(form: AttributesForm, fields: EffectiveField[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const field of fields) {
    const control = form.controls[field.name];
    if (!control || control.disabled) continue;
    const value = normalizeValue(field, control.value);
    if (value !== null) out[field.name] = value;
  }
  return out;
}

/**
 * Attributes for `PATCH /assets/{id}`: only changed, enabled fields; `null` deletes a key.
 * Redacted (disabled) fields are never sent, so their stored values stay untouched.
 */
export function patchAttributes(
  form: AttributesForm,
  fields: EffectiveField[],
  original: Record<string, unknown>,
): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const field of fields) {
    const control = form.controls[field.name];
    if (!control || control.disabled) continue;
    const value = normalizeValue(field, control.value);
    const before = normalizeValue(field, original[field.name] ?? null);
    if (!sameValue(value, before)) out[field.name] = value;
  }
  return out;
}

export interface MappedErrors {
  /** Core asset fields (`name`, `status`, `owner_id`, ...). */
  core: Record<string, string>;
  /** Attribute fields by field name. */
  attrs: Record<string, string>;
  /** Errors without (known) field. */
  general: string[];
}

const ATTR_PREFIXES = ['attributes.', 'attr.', 'custom_fields.', 'fields.'];

/**
 * Splits a 422 problem's `errors[]` into core-field, attribute-field and general messages.
 * Field paths like `attributes.allowed_sources.2` or `body.name` are reduced to the field name.
 */
export function mapServerErrors(problem: Problem | null, attrNames: Iterable<string> = []): MappedErrors {
  const known = new Set(attrNames);
  const out: MappedErrors = { core: {}, attrs: {}, general: [] };
  const add = (bucket: Record<string, string>, key: string, message: string) => {
    bucket[key] = bucket[key] ? `${bucket[key]}; ${message}` : message;
  };
  for (const err of problem?.errors ?? []) {
    let path = (err.field ?? '').replace(/^body\./, '');
    if (!path) {
      out.general.push(err.message);
      continue;
    }
    const prefix = ATTR_PREFIXES.find((p) => path.startsWith(p));
    const isAttr = !!prefix;
    if (prefix) path = path.slice(prefix.length);
    const name = path.split('.').filter((part) => !/^\d+$/.test(part))[0] ?? path;
    if (isAttr || known.has(name)) add(out.attrs, name, err.message);
    else add(out.core, name, err.message);
  }
  if (!problem?.errors?.length && problem?.detail && problem.status === 422) out.general.push(problem.detail);
  return out;
}

/** `serial_number` → `Serial number` (fallback label when a field has none). */
export function humanize(name: string): string {
  const text = name.replace(/_/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

export function fieldLabel(field: { name: string; label?: string | null }): string {
  return field.label?.trim() || humanize(field.name);
}

export interface FieldGroup {
  key: string;
  label: string | null;
  fields: EffectiveField[];
}

/** Fields grouped into form sections in declaration order; ungrouped fields come first. */
export function groupFields(fields: EffectiveField[]): FieldGroup[] {
  const groups = new Map<string, FieldGroup>();
  groups.set('', { key: '', label: null, fields: [] });
  for (const field of fields) {
    const key = field.group?.trim() ?? '';
    let group = groups.get(key);
    if (!group) {
      group = { key, label: key, fields: [] };
      groups.set(key, group);
    }
    group.fields.push(field);
  }
  return [...groups.values()].filter((g) => g.fields.length > 0);
}
