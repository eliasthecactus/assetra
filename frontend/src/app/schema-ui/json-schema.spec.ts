import { FormArray, FormControl, FormGroup } from '@angular/forms';
import { SchemaNode } from '../api/models';
import {
  buildSchemaControl,
  collectSchemaValue,
  enumLabel,
  isHost,
  isSchemaUri,
  nodeAt,
  orderedProperties,
  scalarKind,
  schemaLabel,
  schemaSections,
  SchemaFormModel,
  validateSchemaArray,
  validateSchemaScalar,
} from './json-schema';

/** Shaped like the conn_tls config schema of the contract. */
const TLS: SchemaNode = {
  type: 'object',
  required: ['endpoints'],
  properties: {
    endpoints: {
      type: 'array',
      title: 'Endpoints',
      minItems: 1,
      maxItems: 3,
      'x-assetra-order': 1,
      items: {
        type: 'object',
        required: ['host'],
        properties: {
          host: { type: 'string', format: 'host', title: 'Host' },
          port: { type: 'integer', minimum: 1, maximum: 65535, default: 443 },
          sni: { type: 'string', format: 'fqdn' },
        },
      },
    },
    timeout: { type: 'integer', minimum: 1, maximum: 60, default: 10, 'x-assetra-advanced': true },
    verify: { type: 'boolean', default: true, 'x-assetra-group': 'Verification' },
    ca_bundle: { type: 'string', format: 'pem', 'x-assetra-group': 'Verification' },
    tags: { type: 'array', items: { type: 'string' }, uniqueItems: true },
    protocols: { type: 'array', items: { type: 'string', enum: ['tls1.2', 'tls1.3'] } },
    name_hint: { type: 'string', 'x-assetra-order': 0 },
  },
};

describe('JSON schema subset: keywords', () => {
  const s = (extra: Partial<SchemaNode>): SchemaNode => ({ type: 'string', ...extra });

  it('required and blank values', () => {
    expect(validateSchemaScalar(s({}), '', true)).toEqual({ key: 'required' });
    expect(validateSchemaScalar(s({}), null, true)).toEqual({ key: 'required' });
    expect(validateSchemaScalar(s({}), '', false)).toBeNull();
    expect(validateSchemaScalar({ type: 'integer' }, Number.NaN, true)).toEqual({ key: 'required' });
  });

  it('integer, number, minimum and maximum', () => {
    const port: SchemaNode = { type: 'integer', minimum: 1, maximum: 65535 };
    expect(validateSchemaScalar(port, 443, true)).toBeNull();
    expect(validateSchemaScalar(port, 1.5, true)).toEqual({ key: 'int' });
    expect(validateSchemaScalar(port, 'abc', true)).toEqual({ key: 'decimal' });
    expect(validateSchemaScalar(port, 0, true)).toEqual({ key: 'min', params: { min: 1 } });
    expect(validateSchemaScalar(port, 70000, true)).toEqual({ key: 'max', params: { max: 65535 } });
    expect(validateSchemaScalar({ type: 'number', maximum: 1 }, 0.5, true)).toBeNull();
  });

  it('boolean', () => {
    expect(validateSchemaScalar({ type: 'boolean' }, true, true)).toBeNull();
    expect(validateSchemaScalar({ type: 'boolean' }, 'yes', true)).toEqual({ key: 'bool' });
  });

  it('enum with x-assetra-enum-labels', () => {
    const node = s({ enum: ['a', 'b'], 'x-assetra-enum-labels': { a: 'Alpha' } });
    expect(validateSchemaScalar(node, 'a', true)).toBeNull();
    expect(validateSchemaScalar(node, 'c', true)).toEqual({ key: 'enum', params: { values: 'Alpha, b' } });
    expect(enumLabel(node, 'a')).toBe('Alpha');
    expect(enumLabel(node, 'b')).toBe('b');
    expect(scalarKind(node)).toBe('select');
  });

  it('minLength, maxLength and pattern', () => {
    expect(validateSchemaScalar(s({ minLength: 3 }), 'ab', true)).toEqual({ key: 'minLength', params: { n: 3 } });
    expect(validateSchemaScalar(s({ maxLength: 2 }), 'abc', true)).toEqual({ key: 'maxLength', params: { n: 2 } });
    expect(validateSchemaScalar(s({ pattern: '^[a-z]+$' }), 'abc', true)).toBeNull();
    expect(validateSchemaScalar(s({ pattern: '^[a-z]+$' }), 'ABC', true)).toEqual({ key: 'regex', params: { regex: '^[a-z]+$' } });
  });

  it('formats host, fqdn, ip, cidr, uri, email and timezone', () => {
    expect(validateSchemaScalar(s({ format: 'host' }), 'db01.example.ch', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'host' }), '127.0.0.1', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'host' }), '[::1]', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'host' }), 'not a host', true)).toEqual({ key: 'host' });
    expect(validateSchemaScalar(s({ format: 'fqdn' }), 'example.ch', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'fqdn' }), 'bad_name!', true)).toEqual({ key: 'fqdn' });
    expect(validateSchemaScalar(s({ format: 'ip' }), '10.0.0.300', true)).toEqual({ key: 'ip' });
    expect(validateSchemaScalar(s({ format: 'cidr' }), '10.0.0.0/24', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'cidr' }), '10.0.0.0', true)).toEqual({ key: 'cidr' });
    expect(validateSchemaScalar(s({ format: 'uri' }), 'https://vault.example.ch', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'uri' }), 'http://vault.example.ch', true)).toEqual({ key: 'uri' });
    expect(validateSchemaScalar(s({ format: 'email' }), 'it@example.ch', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'email' }), 'it@', true)).toEqual({ key: 'email' });
    expect(validateSchemaScalar(s({ format: 'timezone' }), 'Europe/Zurich', true)).toBeNull();
    expect(validateSchemaScalar(s({ format: 'timezone' }), 'Mars/Olympus', true)).toEqual({ key: 'timezone' });
  });

  it('allows http:// URIs only where the description mentions it', () => {
    expect(isSchemaUri('http://intranet', { type: 'string', description: 'Base URL (http:// allowed)' })).toBe(true);
    expect(isSchemaUri('ftp://x', { type: 'string', description: 'http://' })).toBe(false);
    expect(isSchemaUri('nonsense', { type: 'string' })).toBe(false);
    expect(isHost('a.b')).toBe(true);
  });

  it('minItems, maxItems and uniqueItems', () => {
    const arr: SchemaNode = { type: 'array', items: { type: 'string' }, minItems: 2, maxItems: 3, uniqueItems: true };
    expect(validateSchemaArray(arr, [], true)).toEqual({ key: 'required' });
    expect(validateSchemaArray(arr, [], false)).toBeNull();
    expect(validateSchemaArray(arr, ['a'], false)).toEqual({ key: 'minItems', params: { n: 2 } });
    expect(validateSchemaArray(arr, ['a', 'b', 'c', 'd'], false)).toEqual({ key: 'maxItems', params: { n: 3 } });
    expect(validateSchemaArray(arr, ['a', 'a'], false)).toEqual({ key: 'uniqueItems' });
    // Blank scalar entries do not count.
    expect(validateSchemaArray(arr, ['a', '', 'b'], false)).toBeNull();
  });

  it('picks the editor from type and format', () => {
    expect(scalarKind({ type: 'integer' })).toBe('integer');
    expect(scalarKind({ type: 'number' })).toBe('number');
    expect(scalarKind({ type: 'boolean' })).toBe('boolean');
    expect(scalarKind(s({ format: 'textarea' }))).toBe('textarea');
    expect(scalarKind(s({ format: 'password' }))).toBe('password');
    expect(scalarKind(s({ format: 'pem' }))).toBe('pem');
    expect(scalarKind(s({ format: 'cron' }))).toBe('cron');
    expect(scalarKind(s({ format: 'timezone' }))).toBe('timezone');
    expect(scalarKind(s({ format: 'asset-ref' }))).toBe('asset-ref');
    expect(scalarKind(s({ format: 'host' }))).toBe('text');
  });

  it('labels from title, else the humanised key', () => {
    expect(schemaLabel('ca_bundle', { type: 'string' })).toBe('Ca bundle');
    expect(schemaLabel('x', { type: 'string', title: 'Explicit' })).toBe('Explicit');
  });
});

describe('JSON schema subset: layout hints', () => {
  it('orders by x-assetra-order, then declaration order', () => {
    expect(orderedProperties(TLS).map((p) => p.key)).toEqual(['name_hint', 'endpoints', 'timeout', 'verify', 'ca_bundle', 'tags', 'protocols']);
    expect(orderedProperties(TLS).find((p) => p.key === 'endpoints')!.required).toBe(true);
  });

  it('builds sections: ungrouped, x-assetra-group, then x-assetra-advanced', () => {
    const sections = schemaSections(TLS);
    expect(sections.map((x) => [x.group, x.advanced, x.properties.map((p) => p.key)])).toEqual([
      [null, false, ['name_hint', 'endpoints', 'tags', 'protocols']],
      ['Verification', false, ['verify', 'ca_bundle']],
      [null, true, ['timeout']],
    ]);
    // Groups only apply at the top level.
    expect(schemaSections(TLS, false).map((x) => x.group)).toEqual([null, null]);
  });

  it('resolves nodes by path', () => {
    expect(nodeAt(TLS, 'endpoints.0.port')?.type).toBe('integer');
    expect(nodeAt(TLS, 'endpoints.x')).toBeNull();
    expect(nodeAt(TLS, 'nope')).toBeNull();
  });
});

describe('JSON schema subset: controls and request values', () => {
  it('builds groups, arrays and enum-array controls with defaults on create', () => {
    const group = buildSchemaControl(TLS, { endpoints: [{ host: 'a.example.ch' }] }, true, true) as FormGroup;
    expect(group.get('endpoints')).toBeInstanceOf(FormArray);
    expect(group.get(['endpoints', 0, 'port'])!.value).toBe(443);
    expect(group.get('protocols')).toBeInstanceOf(FormControl);
    expect(group.get('protocols')!.value).toEqual([]);
    expect(group.get('timeout')!.value).toBe(10);
    expect(group.get('ca_bundle')!.value).toBe('');
  });

  it('does not prefill defaults when editing', () => {
    const group = buildSchemaControl(TLS, { endpoints: [{ host: 'a' }] }, false, true) as FormGroup;
    expect(group.get('timeout')!.value).toBeNull();
    expect(group.get(['endpoints', 0, 'port'])!.value).toBeNull();
  });

  it('omits blank optional values, trims text, keeps pem as entered', () => {
    const model = new SchemaFormModel(TLS, null, false);
    model.addItem('endpoints');
    model.control('endpoints.0.host')!.setValue('  a.example.ch ');
    model.control('ca_bundle')!.setValue('-----BEGIN CERTIFICATE-----\n  x\n');
    model.control('verify')!.setValue(false);
    expect(model.value()).toEqual({
      endpoints: [{ host: 'a.example.ch', port: 443 }],
      verify: false,
      ca_bundle: '-----BEGIN CERTIFICATE-----\n  x\n',
    });
  });

  it('collects scalar arrays without blank entries and numbers from strings', () => {
    const node: SchemaNode = { type: 'object', properties: { tags: { type: 'array', items: { type: 'string' } }, n: { type: 'number' } } };
    const group = buildSchemaControl(node, { tags: ['a', '', 'b'], n: '2.5' }, false, true);
    expect(collectSchemaValue(node, group, true)).toEqual({ tags: ['a', 'b'], n: 2.5 });
    const empty = buildSchemaControl(node, {}, false, true);
    expect(collectSchemaValue(node, empty, true)).toEqual({});
    expect(collectSchemaValue(node, empty, false)).toBeUndefined();
  });

  it('validates the whole form and adds/removes array items', () => {
    const model = new SchemaFormModel(TLS);
    expect(model.validate()).toBe(false);
    expect(model.control('endpoints')!.errors).toEqual({ schema: { key: 'required' } });
    model.addItem('endpoints');
    model.addItem('endpoints');
    expect((model.control('endpoints') as FormArray).length).toBe(2);
    expect(model.revision()).toBe(2);
    model.control('endpoints.0.host')!.setValue('a.example.ch');
    model.control('endpoints.1.host')!.setValue('b.example.ch');
    expect(model.validate()).toBe(true);
    model.removeItem('endpoints', 0);
    expect(model.value()['endpoints']).toEqual([{ host: 'b.example.ch', port: 443 }]);
  });

  it('maps server errors by path, falling back to the closest control', () => {
    const model = new SchemaFormModel(TLS, { endpoints: [{ host: 'a' }, { host: 'b' }] }, false);
    const rest = model.applyServerErrors(
      [
        { field: 'config.endpoints.1.port', message: 'out of range' },
        { field: 'config.endpoints.7.host', message: 'unknown item' },
        { field: 'config.bogus', message: 'unknown key' },
        { field: 'name', message: 'taken' },
      ],
      'config',
    );
    expect(model.serverErrors()).toEqual({
      'endpoints.1.port': 'out of range',
      endpoints: 'endpoints.7.host: unknown item',
      '': 'bogus: unknown key',
    });
    expect(rest).toEqual([{ field: 'name', message: 'taken' }]);
    expect(model.submitted()).toBe(true);
    model.removeItem('endpoints', 1);
    expect(model.serverErrors()['endpoints.1.port']).toBeUndefined();
    model.clearServerErrors('');
    expect(model.serverErrors()['']).toBeUndefined();
  });

  it('disables and enables the whole form', () => {
    const model = new SchemaFormModel(TLS);
    model.setDisabled(true);
    expect(model.form.disabled).toBe(true);
    model.setDisabled(false);
    expect(model.form.enabled).toBe(true);
  });
});
