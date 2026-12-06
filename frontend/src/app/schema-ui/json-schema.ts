import { AbstractControl, FormArray, FormControl, FormGroup, ValidationErrors, ValidatorFn } from '@angular/forms';
import { signal } from '@angular/core';
import { SchemaNode } from '../api/models';
import { ProblemError } from '../core/problem';
import { compileRegex, FieldError, isCidr, isEmail, isEmptyValue, isFqdn, isIp } from './field-validation';

/*
 * Generic forms for the JSON Schema subset of the API contract ("Connector schema format"): connector
 * `config_schema` / `secrets_schema` and job `payload_schema`. Supported keywords: type, title, description,
 * default, examples, properties, required, items, minItems, maxItems, uniqueItems, enum, minLength, maxLength,
 * pattern, format, minimum, maximum, writeOnly and the `x-assetra-*` hints. Anything else is ignored.
 */

/** A property of an object node, in form order. */
export interface SchemaProperty {
  key: string;
  node: SchemaNode;
  required: boolean;
}

/** Properties of one form section: ungrouped first, then `x-assetra-group` sections, then "Advanced". */
export interface SchemaSection {
  /** `x-assetra-group` heading (top level only); null for ungrouped properties and the advanced section. */
  group: string | null;
  advanced: boolean;
  properties: SchemaProperty[];
}

/** Single-line host name: DNS name with one or more labels. */
const HOSTNAME = /^(?=.{1,253}\.?$)([a-z0-9_](?:[a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9_](?:[a-z0-9-]{0,61}[a-z0-9])?)*\.?$/i;

export function isHost(value: string): boolean {
  const v = value.startsWith('[') && value.endsWith(']') ? value.slice(1, -1) : value;
  return isIp(v) || HOSTNAME.test(value);
}

/** `uri`: absolute `https://` URL; `http://` only where the description says so. */
export function isSchemaUri(value: string, node: SchemaNode): boolean {
  try {
    const url = new URL(value);
    const httpAllowed = /http:\/\//i.test(node.description ?? '');
    return !!url.hostname && (url.protocol === 'https:' || (httpAllowed && url.protocol === 'http:'));
  } catch {
    return false;
  }
}

let zoneCache: string[] | null = null;

/** IANA time zones known to the browser (plus UTC). */
export function timeZones(): string[] {
  if (!zoneCache) {
    const intl = Intl as unknown as { supportedValuesOf?: (key: string) => string[] };
    const zones = intl.supportedValuesOf?.('timeZone') ?? [];
    zoneCache = [...new Set(['UTC', ...zones])];
  }
  return zoneCache;
}

/** Properties of an object node in form order (`x-assetra-order` first, then declaration order). */
export function orderedProperties(node: SchemaNode): SchemaProperty[] {
  const required = new Set(node.required ?? []);
  return Object.entries(node.properties ?? {})
    .map(([key, child], index) => ({ key, node: child, required: required.has(key), index }))
    .sort((a, b) => {
      const oa = a.node['x-assetra-order'];
      const ob = b.node['x-assetra-order'];
      if (oa !== undefined && ob !== undefined && oa !== ob) return oa - ob;
      if (oa !== undefined && ob === undefined) return -1;
      if (oa === undefined && ob !== undefined) return 1;
      return a.index - b.index;
    })
    .map(({ key, node: child, required: req }) => ({ key, node: child, required: req }));
}

/** Sections of an object node; groups apply at the top level only (`topLevel`). */
export function schemaSections(node: SchemaNode, topLevel = true): SchemaSection[] {
  const ungrouped: SchemaProperty[] = [];
  const groups = new Map<string, SchemaProperty[]>();
  const advanced: SchemaProperty[] = [];
  for (const prop of orderedProperties(node)) {
    if (prop.node['x-assetra-advanced']) {
      advanced.push(prop);
      continue;
    }
    const group = topLevel ? prop.node['x-assetra-group'] : undefined;
    if (group) {
      const list = groups.get(group) ?? [];
      list.push(prop);
      groups.set(group, list);
    } else ungrouped.push(prop);
  }
  const out: SchemaSection[] = [];
  if (ungrouped.length) out.push({ group: null, advanced: false, properties: ungrouped });
  for (const [group, properties] of groups) out.push({ group, advanced: false, properties });
  if (advanced.length) out.push({ group: null, advanced: true, properties: advanced });
  return out;
}

/** Label of a property: `title`, else the key with underscores as spaces. */
export function schemaLabel(key: string, node: SchemaNode): string {
  if (node.title) return node.title;
  const words = key.replace(/[_-]+/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Label of an enum value (`x-assetra-enum-labels`, else the value). */
export function enumLabel(node: SchemaNode, value: string): string {
  return node['x-assetra-enum-labels']?.[value] ?? value;
}

export type ScalarKind =
  | 'text'
  | 'textarea'
  | 'password'
  | 'pem'
  | 'select'
  | 'integer'
  | 'number'
  | 'boolean'
  | 'cron'
  | 'timezone'
  | 'asset-ref';

/** Editor for a scalar node. */
export function scalarKind(node: SchemaNode): ScalarKind {
  switch (node.type) {
    case 'boolean':
      return 'boolean';
    case 'integer':
      return 'integer';
    case 'number':
      return 'number';
    default:
      break;
  }
  if (node.enum?.length) return 'select';
  switch (node.format) {
    case 'textarea':
      return 'textarea';
    case 'password':
      return 'password';
    case 'pem':
      return 'pem';
    case 'cron':
      return 'cron';
    case 'timezone':
      return 'timezone';
    case 'asset-ref':
      return 'asset-ref';
    default:
      return 'text';
  }
}

/** Array whose items are scalars with an `enum`: rendered as one multi-select. */
export function isEnumArray(node: SchemaNode): boolean {
  return node.type === 'array' && !!node.items && node.items.type === 'string' && !!node.items.enum?.length;
}

export function isObjectArray(node: SchemaNode): boolean {
  return node.type === 'array' && node.items?.type === 'object';
}

/** Value that counts as "not entered" (omitted from the request). */
export function isBlank(value: unknown): boolean {
  return isEmptyValue(value) || (typeof value === 'number' && Number.isNaN(value));
}

/** Checks one scalar value against its node (`required` from the parent object). */
export function validateSchemaScalar(node: SchemaNode, value: unknown, required: boolean): FieldError | null {
  if (isBlank(value)) return required ? { key: 'required' } : null;
  switch (node.type) {
    case 'boolean':
      return typeof value === 'boolean' ? null : { key: 'bool' };
    case 'integer':
    case 'number': {
      const n = typeof value === 'number' ? value : Number(value);
      if (!Number.isFinite(n)) return { key: 'decimal' };
      if (node.type === 'integer' && !Number.isInteger(n)) return { key: 'int' };
      if (node.minimum !== undefined && n < node.minimum) return { key: 'min', params: { min: node.minimum } };
      if (node.maximum !== undefined && n > node.maximum) return { key: 'max', params: { max: node.maximum } };
      return null;
    }
    case 'string':
      break;
    default:
      return null;
  }
  if (typeof value !== 'string') return { key: 'string' };
  if (node.enum?.length && !node.enum.includes(value)) {
    return { key: 'enum', params: { values: node.enum.map((v) => enumLabel(node, v)).join(', ') } };
  }
  if (node.minLength !== undefined && value.length < node.minLength) return { key: 'minLength', params: { n: node.minLength } };
  if (node.maxLength !== undefined && value.length > node.maxLength) return { key: 'maxLength', params: { n: node.maxLength } };
  const v = value.trim();
  switch (node.format) {
    case 'host':
      if (!isHost(v)) return { key: 'host' };
      break;
    case 'fqdn':
      if (!isFqdn(v)) return { key: 'fqdn' };
      break;
    case 'ip':
      if (!isIp(v)) return { key: 'ip' };
      break;
    case 'cidr':
      if (!isCidr(v)) return { key: 'cidr' };
      break;
    case 'uri':
      if (!isSchemaUri(v, node)) return { key: 'uri' };
      break;
    case 'email':
      if (!isEmail(v)) return { key: 'email' };
      break;
    case 'timezone':
      if (timeZones().length > 1 && !timeZones().includes(v)) return { key: 'timezone' };
      break;
    default:
      break;
  }
  if (node.pattern) {
    const re = compileRegex(node.pattern);
    if (re && !re.test(value)) return { key: 'regex', params: { regex: node.pattern } };
  }
  return null;
}

/** Checks the length and uniqueness of an array value. */
export function validateSchemaArray(node: SchemaNode, value: unknown[] | null | undefined, required: boolean): FieldError | null {
  const items = (value ?? []).filter((v) => !(node.items?.type !== 'object' && isBlank(v)));
  if (!items.length) {
    if (required) return { key: 'required' };
    return null;
  }
  if (node.minItems !== undefined && items.length < node.minItems) return { key: 'minItems', params: { n: node.minItems } };
  if (node.maxItems !== undefined && items.length > node.maxItems) return { key: 'maxItems', params: { n: node.maxItems } };
  if (node.uniqueItems) {
    const seen = new Set(items.map((v) => JSON.stringify(v)));
    if (seen.size !== items.length) return { key: 'uniqueItems' };
  }
  return null;
}

function scalarValidator(node: SchemaNode, required: boolean): ValidatorFn {
  return (c: AbstractControl): ValidationErrors | null => {
    const error = validateSchemaScalar(node, c.value, required);
    return error ? { schema: error } : null;
  };
}

function arrayValidator(node: SchemaNode, required: boolean): ValidatorFn {
  return (c: AbstractControl): ValidationErrors | null => {
    const raw = c instanceof FormArray ? c.getRawValue() : (c.value as unknown[] | null);
    const error = validateSchemaArray(node, Array.isArray(raw) ? raw : [], required);
    return error ? { schema: error } : null;
  };
}

/** Initial scalar value: the stored value, else the default (when defaults apply), else null. */
function initial(node: SchemaNode, value: unknown, useDefaults: boolean): unknown {
  if (value !== undefined && value !== null) return value;
  if (useDefaults && node.default !== undefined) return node.default;
  const picker = !!node.enum?.length || ['timezone', 'asset-ref', 'cron'].includes(node.format ?? '');
  return node.type === 'string' && !picker ? '' : null;
}

/**
 * Reactive control for a node: object → FormGroup, array of objects or of free scalars → FormArray,
 * array of enum strings → FormControl<string[]>, scalar → FormControl.
 */
export function buildSchemaControl(node: SchemaNode, value: unknown, useDefaults: boolean, required = false): AbstractControl {
  if (node.type === 'object') {
    const current = value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
    const controls: Record<string, AbstractControl> = {};
    for (const prop of orderedProperties(node)) {
      controls[prop.key] = buildSchemaControl(prop.node, current[prop.key], useDefaults, prop.required);
    }
    return new FormGroup(controls);
  }
  if (node.type === 'array') {
    let items = Array.isArray(value) ? value : undefined;
    if (items === undefined && useDefaults && Array.isArray(node.default)) items = node.default;
    if (isEnumArray(node)) return new FormControl<string[]>([...((items as string[]) ?? [])], arrayValidator(node, required));
    const item = node.items ?? { type: 'string' };
    const list = (items ?? []).map((v) => buildSchemaControl(item, v, useDefaults, true));
    return new FormArray(list, arrayValidator(node, required));
  }
  return new FormControl(initial(node, value, useDefaults), scalarValidator(node, required));
}

/** Request value of a control: empty optional values are omitted (`undefined`), never sent as null or "". */
export function collectSchemaValue(node: SchemaNode, control: AbstractControl, required = false): unknown {
  if (node.type === 'object') {
    const group = control as FormGroup;
    const out: Record<string, unknown> = {};
    for (const prop of orderedProperties(node)) {
      const child = group.controls[prop.key];
      if (!child) continue;
      const v = collectSchemaValue(prop.node, child, prop.required);
      if (v !== undefined) out[prop.key] = v;
    }
    return Object.keys(out).length || required ? out : undefined;
  }
  if (node.type === 'array') {
    if (isEnumArray(node)) {
      const v = (control.value as string[] | null) ?? [];
      return v.length ? [...v] : undefined;
    }
    const arr = control as FormArray;
    const item = node.items ?? { type: 'string' };
    const values = arr.controls
      .map((c) => collectSchemaValue(item, c, item.type === 'object'))
      .filter((v) => v !== undefined);
    return values.length ? values : undefined;
  }
  const raw = control.value as unknown;
  if (isBlank(raw)) return undefined;
  switch (node.type) {
    case 'integer':
    case 'number':
      return typeof raw === 'number' ? raw : Number(raw);
    case 'boolean':
      return raw === true;
    default: {
      if (typeof raw !== 'string') return raw;
      const keepRaw = node.format === 'password' || node.format === 'pem' || node.format === 'textarea';
      return keepRaw ? raw : raw.trim();
    }
  }
}

/** Splits a request path (`endpoints.1.port`) into control path segments. */
export function pathSegments(path: string): string[] {
  return path.split('.').filter((s) => s !== '');
}

export function joinPath(base: string, key: string | number): string {
  return base ? `${base}.${key}` : String(key);
}

/** Node at a path of the schema (array indices step into `items`). */
export function nodeAt(root: SchemaNode, path: string): SchemaNode | null {
  let node: SchemaNode | undefined = root;
  for (const seg of pathSegments(path)) {
    if (!node) return null;
    if (node.type === 'object') node = node.properties?.[seg];
    else if (node.type === 'array') node = /^\d+$/.test(seg) ? node.items : undefined;
    else return null;
  }
  return node ?? null;
}

/**
 * State of one generic form: the reactive form built from a schema, the server errors by path (relative to
 * the schema root, e.g. `endpoints.1.port`) and the "submitted" flag that reveals errors of untouched fields.
 */
export class SchemaFormModel {
  readonly form: FormGroup;
  readonly serverErrors = signal<Record<string, string>>({});
  readonly submitted = signal(false);
  /** Bumped on structural changes (array items added/removed) so views re-render. */
  readonly revision = signal(0);

  constructor(
    readonly schema: SchemaNode,
    value: Record<string, unknown> | null = null,
    /** Prefill `default`s (create forms); new array items always get their defaults. */
    readonly useDefaults = true,
  ) {
    this.form = buildSchemaControl(schema, value ?? {}, useDefaults, true) as FormGroup;
  }

  control(path: string): AbstractControl | null {
    return path ? this.form.get(pathSegments(path)) : this.form;
  }

  /** The request value (always an object at the root). */
  value(): Record<string, unknown> {
    return (collectSchemaValue(this.schema, this.form, true) as Record<string, unknown>) ?? {};
  }

  /** Marks every control as touched and reports whether the client-side checks pass. */
  validate(): boolean {
    this.submitted.set(true);
    this.form.markAllAsTouched();
    this.form.updateValueAndValidity();
    return this.form.valid;
  }

  setDisabled(disabled: boolean): void {
    if (disabled) this.form.disable({ emitEvent: false });
    else this.form.enable({ emitEvent: false });
  }

  addItem(path: string): void {
    const arr = this.control(path);
    const node = nodeAt(this.schema, path);
    if (!(arr instanceof FormArray) || !node?.items) return;
    arr.push(buildSchemaControl(node.items, undefined, true, true));
    arr.markAsDirty();
    this.revision.update((n) => n + 1);
  }

  removeItem(path: string, index: number): void {
    const arr = this.control(path);
    if (!(arr instanceof FormArray)) return;
    arr.removeAt(index);
    arr.markAsDirty();
    arr.markAsTouched();
    this.clearServerErrors(path, true);
    this.revision.update((n) => n + 1);
  }

  /**
   * Maps 422 errors of this form (`errors[].field` = `<prefix>.<path>`) to their controls; returns the errors
   * that belong to no control of the form (shown as a general message).
   */
  applyServerErrors(errors: ProblemError[], prefix: string): ProblemError[] {
    const mapped: Record<string, string> = {};
    const rest: ProblemError[] = [];
    const lead = `${prefix}.`;
    for (const e of errors) {
      const field = e.field ?? '';
      if (field !== prefix && !field.startsWith(lead)) {
        rest.push(e);
        continue;
      }
      const original = field === prefix ? '' : field.slice(lead.length);
      let path = original;
      // An error on a key without a control of its own (unknown key, item index out of range) is shown on the
      // closest ancestor, naming the original path.
      while (path && !this.control(path)) path = pathSegments(path).slice(0, -1).join('.');
      const message = path === original ? e.message : `${original}: ${e.message}`;
      mapped[path] = mapped[path] ? `${mapped[path]}; ${message}` : message;
    }
    this.serverErrors.set(mapped);
    this.submitted.set(true);
    return rest;
  }

  clearServerErrors(path: string, descendants = false): void {
    const current = this.serverErrors();
    const keys = Object.keys(current).filter((k) => k === path || (descendants && k.startsWith(`${path}.`)));
    if (!keys.length) return;
    const next = { ...current };
    for (const k of keys) delete next[k];
    this.serverErrors.set(next);
  }
}
