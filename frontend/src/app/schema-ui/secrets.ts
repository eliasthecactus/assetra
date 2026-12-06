import { computed, signal } from '@angular/core';
import { SchemaNode } from '../api/models';
import { ProblemError } from '../core/problem';
import { FieldError } from './field-validation';
import { orderedProperties, schemaLabel, validateSchemaScalar } from './json-schema';

/** What the form does with one secret: keep the stored value, set (or replace) it, or clear it. */
export type SecretMode = 'keep' | 'set' | 'clear';

export interface SecretEntry {
  key: string;
  label: string;
  node: SchemaNode;
  /** Needed to create an instance (`secrets_schema.required`). */
  required: boolean;
  /** The instance has a stored value (`ConnectorInstance.secrets_set`). */
  stored: boolean;
  /** Multi-line (`format: pem`). */
  multiline: boolean;
}

export interface SecretState {
  mode: SecretMode;
  value: string;
}

/**
 * Write-only secrets of a connector (`secrets_schema`): never prefilled; stored ones show "stored" with Replace and
 * Clear; only changed secrets are sent (`string` = set or replace, `null` = clear, omitted = keep).
 */
export class SecretsModel {
  readonly entries: SecretEntry[];
  readonly state = signal<Record<string, SecretState>>({});
  readonly submitted = signal(false);
  readonly serverErrors = signal<Record<string, string>>({});

  readonly errors = computed<Record<string, FieldError>>(() => {
    const out: Record<string, FieldError> = {};
    const state = this.state();
    for (const e of this.entries) {
      const s = state[e.key];
      if (s.mode === 'keep' && e.stored) continue;
      if (s.mode === 'clear') continue;
      // A required secret must be entered when nothing is stored (create, or a secret added to the kind later).
      const error = validateSchemaScalar({ ...e.node, format: undefined }, s.value, e.required && !e.stored);
      if (error) out[e.key] = error;
      else if (s.mode === 'set' && e.stored && !s.value) out[e.key] = { key: 'required' };
    }
    return out;
  });

  /** Some secret will be set, replaced or cleared. */
  readonly dirty = computed(() => Object.keys(this.value()).length > 0);

  constructor(
    schema: SchemaNode | null,
    secretsSet: readonly string[] = [],
  ) {
    const stored = new Set(secretsSet);
    this.entries = schema
      ? orderedProperties(schema).map((p) => ({
          key: p.key,
          label: schemaLabel(p.key, p.node),
          node: p.node,
          required: p.required,
          stored: stored.has(p.key),
          multiline: p.node.format === 'pem',
        }))
      : [];
    this.reset();
  }

  reset(): void {
    const state: Record<string, SecretState> = {};
    for (const e of this.entries) state[e.key] = { mode: e.stored ? 'keep' : 'set', value: '' };
    this.state.set(state);
    this.serverErrors.set({});
    this.submitted.set(false);
  }

  mode(key: string): SecretMode {
    return this.state()[key]?.mode ?? 'keep';
  }

  setValue(key: string, value: string): void {
    this.state.update((s) => ({ ...s, [key]: { mode: 'set', value } }));
    this.clearServerError(key);
  }

  /** Shows an input for a stored secret (Replace). */
  replace(key: string): void {
    this.state.update((s) => ({ ...s, [key]: { mode: 'set', value: '' } }));
  }

  /** Marks a stored secret for removal (Clear). Required secrets cannot be cleared. */
  clear(key: string): void {
    const entry = this.entries.find((e) => e.key === key);
    if (!entry?.stored || entry.required) return;
    this.state.update((s) => ({ ...s, [key]: { mode: 'clear', value: '' } }));
    this.clearServerError(key);
  }

  /** Back to the stored value (undo Replace / Clear). */
  keep(key: string): void {
    const entry = this.entries.find((e) => e.key === key);
    this.state.update((s) => ({ ...s, [key]: { mode: entry?.stored ? 'keep' : 'set', value: '' } }));
    this.clearServerError(key);
  }

  /** Changed secrets only: entered values (set / replace) and `null` for cleared stored ones. */
  value(): Record<string, string | null> {
    const out: Record<string, string | null> = {};
    const state = this.state();
    for (const e of this.entries) {
      const s = state[e.key];
      if (s.mode === 'set' && s.value !== '') out[e.key] = s.value;
      else if (s.mode === 'clear' && e.stored) out[e.key] = null;
    }
    return out;
  }

  /** Entered values only (create and kind test: there is nothing to clear). */
  newValues(): Record<string, string> {
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(this.value())) if (v !== null) out[k] = v;
    return out;
  }

  validate(): boolean {
    this.submitted.set(true);
    return Object.keys(this.errors()).length === 0;
  }

  /** Maps `secrets.<name>` errors; returns the others. */
  applyServerErrors(errors: ProblemError[]): ProblemError[] {
    const mapped: Record<string, string> = {};
    const rest: ProblemError[] = [];
    for (const e of errors) {
      const m = /^secrets(?:\.(.+))?$/.exec(e.field ?? '');
      if (!m) {
        rest.push(e);
        continue;
      }
      const key = m[1] && this.entries.some((x) => x.key === m[1]) ? m[1] : '';
      const message = key || !m[1] ? e.message : `${m[1]}: ${e.message}`;
      mapped[key] = mapped[key] ? `${mapped[key]}; ${message}` : message;
    }
    this.serverErrors.set(mapped);
    this.submitted.set(true);
    return rest;
  }

  private clearServerError(key: string): void {
    if (!(key in this.serverErrors())) return;
    const next = { ...this.serverErrors() };
    delete next[key];
    this.serverErrors.set(next);
  }
}
