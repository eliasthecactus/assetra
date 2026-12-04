import { EffectiveField } from '../api/models';
import { Problem } from '../core/problem';
import {
  buildAttributesForm,
  createAttributes,
  fieldLabel,
  groupFields,
  mapServerErrors,
  normalizeValue,
  patchAttributes,
} from './attributes-form';

const field = (name: string, extra: Partial<EffectiveField> = {}): EffectiveField => ({
  name,
  type: 'string',
  inherited_from: 'laptop',
  custom: false,
  ...extra,
});

const fields: EffectiveField[] = [
  field('serial_number', { required: true }),
  field('os', { type: 'enum', values: ['Windows 11', 'macOS'], default: 'macOS', group: 'Software' }),
  field('allowed_sources', { type: 'cidr', many: true, group: 'Network' }),
  field('price', { type: 'money' }),
  field('vuln_notes', { type: 'text', sensitivity: 'confidential' }),
];

describe('attributes form', () => {
  it('builds one control per field with defaults only when asked', () => {
    const blank = buildAttributesForm(fields);
    expect(Object.keys(blank.controls)).toEqual(fields.map((f) => f.name));
    expect(blank.controls['os'].value).toBeNull();
    expect(blank.controls['allowed_sources'].value).toEqual([]);

    const withDefaults = buildAttributesForm(fields, {}, { useDefaults: true });
    expect(withDefaults.controls['os'].value).toBe('macOS');
  });

  it('keeps stored values, copies them and disables redacted fields', () => {
    const stored = { serial_number: 'X1', allowed_sources: ['10.0.0.0/8'], vuln_notes: null };
    const form = buildAttributesForm(fields, stored, { redacted: ['vuln_notes'] });
    expect(form.controls['serial_number'].value).toBe('X1');
    expect(form.controls['allowed_sources'].value).not.toBe(stored.allowed_sources);
    expect(form.controls['vuln_notes'].disabled).toBe(true);
    expect(form.controls['serial_number'].valid).toBe(true);
  });

  it('marks invalid values through the field validator', () => {
    const form = buildAttributesForm(fields, { allowed_sources: ['nope'] });
    expect(form.controls['serial_number'].errors).toEqual({ field: { key: 'required' } });
    expect(form.controls['allowed_sources'].errors?.['field'].key).toBe('cidr');
  });

  it('normalizes wire values', () => {
    expect(normalizeValue(field('x'), '  a  ')).toBe('a');
    expect(normalizeValue(field('x'), '   ')).toBeNull();
    expect(normalizeValue(field('x', { type: 'text' }), ' keep\n')).toBe(' keep\n');
    expect(normalizeValue(field('x', { many: true }), ['a', '', null, ' b '])).toEqual(['a', 'b']);
    expect(normalizeValue(field('x', { many: true }), [])).toBeNull();
    expect(normalizeValue(field('x', { type: 'money' }), { amount: null, currency: '' })).toBeNull();
    expect(normalizeValue(field('x', { type: 'money' }), { amount: 5, currency: 'chf ' })).toEqual({
      amount: 5,
      currency: 'CHF',
    });
    expect(normalizeValue(field('x', { type: 'int' }), 0)).toBe(0);
    expect(normalizeValue(field('x', { type: 'bool' }), false)).toBe(false);
  });

  it('creates only non-empty, enabled attributes', () => {
    const form = buildAttributesForm(fields, {}, { useDefaults: true });
    form.controls['serial_number'].setValue(' SN-1 ');
    form.controls['allowed_sources'].setValue(['10.0.0.0/8', '']);
    expect(createAttributes(form, fields)).toEqual({
      serial_number: 'SN-1',
      os: 'macOS',
      allowed_sources: ['10.0.0.0/8'],
    });
  });

  it('patches only changed fields, null deletes, redacted fields are never sent', () => {
    const original = { serial_number: 'SN-1', os: 'macOS', vuln_notes: null };
    const form = buildAttributesForm(fields, original, { redacted: ['vuln_notes'] });
    expect(patchAttributes(form, fields, original)).toEqual({});

    form.controls['os'].setValue(null);
    form.controls['price'].setValue({ amount: 1200, currency: 'CHF' });
    expect(patchAttributes(form, fields, original)).toEqual({ os: null, price: { amount: 1200, currency: 'CHF' } });
  });

  it('maps 422 problem errors to core fields, attributes and general messages', () => {
    const problem: Problem = {
      type: 'https://assetra.dev/problems/validation-failed',
      title: 'Validation failed',
      status: 422,
      errors: [
        { field: 'name', message: 'must not be empty' },
        { field: 'body.status', message: 'unknown status' },
        { field: 'attributes.serial_number', message: 'already used' },
        { field: 'attributes.allowed_sources.1', message: 'not a CIDR' },
        { field: 'attr.allowed_sources', message: 'too many' },
        { field: 'os', message: 'not allowed' },
        { field: null, message: 'type is disabled' },
      ],
    };
    const mapped = mapServerErrors(problem, ['os']);
    expect(mapped.core).toEqual({ name: 'must not be empty', status: 'unknown status' });
    expect(mapped.attrs).toEqual({
      serial_number: 'already used',
      allowed_sources: 'not a CIDR; too many',
      os: 'not allowed',
    });
    expect(mapped.general).toEqual(['type is disabled']);
  });

  it('falls back to the problem detail for 422 without errors', () => {
    const mapped = mapServerErrors({ type: 'x', title: 'Validation failed', status: 422, detail: 'bad filter at 4' });
    expect(mapped.general).toEqual(['bad filter at 4']);
  });

  it('groups fields into sections, ungrouped first', () => {
    const groups = groupFields(fields);
    expect(groups.map((g) => g.key)).toEqual(['', 'Software', 'Network']);
    expect(groups[0].fields.map((f) => f.name)).toEqual(['serial_number', 'price', 'vuln_notes']);
  });

  it('derives labels from names when none is set', () => {
    expect(fieldLabel({ name: 'serial_number' })).toBe('Serial number');
    expect(fieldLabel({ name: 'os', label: 'Operating system' })).toBe('Operating system');
  });
});
