import { AbstractControl, ValidationErrors, ValidatorFn } from '@angular/forms';
import { FieldDef, FieldType } from '../api/models';

/** A validation failure: i18n key below `validation.` plus interpolation params. */
export interface FieldError {
  key: string;
  params?: Record<string, string | number>;
}

const IPV4 = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
const MAC = /^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$|^([0-9a-f]{4}\.){2}[0-9a-f]{4}$/i;
const FQDN = /^(?=.{1,253}\.?$)(?!-)([a-z0-9_](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]\.?$/i;
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const SEMVER =
  /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-((?:0|[1-9]\d*|\d*[a-z-][0-9a-z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-z-][0-9a-z-]*))*))?(?:\+([0-9a-z-]+(?:\.[0-9a-z-]+)*))?$/i;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const CURRENCY = /^[A-Z]{3}$/;

export function isIPv6(value: string): boolean {
  const lastColon = value.lastIndexOf(':');
  if (lastColon < 0) return false;
  let v = value;
  let extraGroups = 0;
  // An embedded IPv4 tail (::ffff:10.0.0.1) counts as two groups.
  const tail = v.slice(lastColon + 1);
  if (tail.includes('.')) {
    if (!IPV4.test(tail)) return false;
    v = `${v.slice(0, lastColon + 1)}0`;
    extraGroups = 1;
  }
  const halves = v.split('::');
  if (halves.length > 2) return false;
  const groups = halves.flatMap((h) => (h === '' ? [] : h.split(':')));
  if (groups.some((g) => !/^[0-9a-f]{1,4}$/i.test(g))) return false;
  const count = groups.length + extraGroups;
  return halves.length === 2 ? count < 8 : count === 8;
}
export function isIp(value: string): boolean {
  return IPV4.test(value) || isIPv6(value);
}

export function isCidr(value: string): boolean {
  const [addr, prefix, ...rest] = value.split('/');
  if (rest.length || prefix === undefined || !/^\d{1,3}$/.test(prefix)) return false;
  const bits = Number(prefix);
  if (IPV4.test(addr)) return bits <= 32;
  return isIPv6(addr) && bits <= 128;
}

export function isFqdn(value: string): boolean {
  return FQDN.test(value);
}

export function isEmail(value: string): boolean {
  return EMAIL.test(value);
}

export function isUrl(value: string): boolean {
  try {
    const url = new URL(value);
    return (url.protocol === 'http:' || url.protocol === 'https:') && !!url.hostname;
  } catch {
    return false;
  }
}

export function isValidDate(value: string): boolean {
  if (!DATE.test(value)) return false;
  const d = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().startsWith(value);
}

export function isEmptyValue(value: unknown): boolean {
  return (
    value === null ||
    value === undefined ||
    (typeof value === 'string' && value.trim() === '') ||
    (Array.isArray(value) && value.length === 0)
  );
}

const STRING_FORMATS: Partial<Record<FieldType, (v: string) => boolean>> = {
  ip: isIp,
  cidr: isCidr,
  mac: (v) => MAC.test(v),
  fqdn: (v) => FQDN.test(v),
  url: isUrl,
  email: (v) => EMAIL.test(v),
  semver: (v) => SEMVER.test(v),
};

/** Validates one non-empty scalar value (a single item for `many` fields). */
export function validateScalar(field: FieldDef, value: unknown): FieldError | null {
  const type = field.type;
  switch (type) {
    case 'int':
      if (typeof value !== 'number' || !Number.isInteger(value)) return { key: 'int' };
      return checkRange(field, value);
    case 'decimal':
      if (typeof value !== 'number' || !Number.isFinite(value)) return { key: 'decimal' };
      return checkRange(field, value);
    case 'bool':
      return typeof value === 'boolean' ? null : { key: 'bool' };
    case 'date':
      return typeof value === 'string' && isValidDate(value) ? null : { key: 'date' };
    case 'datetime':
      return typeof value === 'string' && !Number.isNaN(Date.parse(value)) ? null : { key: 'datetime' };
    case 'enum':
      return typeof value === 'string' && (field.values ?? []).includes(value)
        ? null
        : { key: 'enum', params: { values: (field.values ?? []).join(', ') } };
    case 'multi_enum': {
      if (!Array.isArray(value)) return { key: 'enum', params: { values: (field.values ?? []).join(', ') } };
      const bad = value.find((v) => !(field.values ?? []).includes(v as string));
      return bad === undefined ? null : { key: 'enum', params: { values: (field.values ?? []).join(', ') } };
    }
    case 'money': {
      const m = value as { amount?: unknown; currency?: unknown } | null;
      if (!m || typeof m !== 'object') return { key: 'money' };
      if (typeof m.amount !== 'number' || !Number.isFinite(m.amount)) return { key: 'moneyAmount' };
      if (typeof m.currency !== 'string' || !CURRENCY.test(m.currency)) return { key: 'currency' };
      return checkRange(field, m.amount);
    }
    case 'asset_ref':
    case 'principal_ref':
      return typeof value === 'string' && value.length > 0 ? null : { key: 'reference' };
    default: {
      if (typeof value !== 'string') return { key: 'string' };
      const format = STRING_FORMATS[type];
      if (format && !format(value.trim())) return { key: type };
      if (field.regex) {
        const re = compileRegex(field.regex);
        if (re && !re.test(value)) return { key: 'regex', params: { regex: field.regex } };
      }
      return null;
    }
  }
}

/** Anchored regex of a field definition; `null` when the pattern does not compile. */
export function compileRegex(pattern: string): RegExp | null {
  try {
    return new RegExp(`^(?:${pattern})$`);
  } catch {
    return null;
  }
}

function checkRange(field: FieldDef, value: number): FieldError | null {
  if (field.min != null && value < field.min) return { key: 'min', params: { min: field.min } };
  if (field.max != null && value > field.max) return { key: 'max', params: { max: field.max } };
  return null;
}

/** Validates a field value as stored in `Asset.attributes` (wire format). */
export function validateFieldValue(field: FieldDef, value: unknown): FieldError | null {
  if (isEmptyValue(value)) return field.required ? { key: 'required' } : null;
  if (field.many) {
    if (!Array.isArray(value)) return { key: 'list' };
    for (let i = 0; i < value.length; i++) {
      if (isEmptyValue(value[i])) return { key: 'listItemEmpty', params: { index: i + 1 } };
      const err = validateScalar(field, value[i]);
      if (err) return { ...err, params: { ...err.params, index: i + 1 } };
    }
    return null;
  }
  return validateScalar(field, value);
}

/** Angular validator wrapper: `{ field: FieldError }` on failure. */
export function fieldValidator(field: FieldDef): ValidatorFn {
  return (control: AbstractControl): ValidationErrors | null => {
    const err = validateFieldValue(field, control.value);
    return err ? { field: err } : null;
  };
}
