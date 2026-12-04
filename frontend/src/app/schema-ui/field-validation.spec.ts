import { FormControl } from '@angular/forms';
import { FieldDef } from '../api/models';
import {
  compileRegex,
  fieldValidator,
  isCidr,
  isEmptyValue,
  isIp,
  isIPv6,
  isUrl,
  isValidDate,
  validateFieldValue,
} from './field-validation';

const f = (type: FieldDef['type'], extra: Partial<FieldDef> = {}): FieldDef => ({ type, ...extra });

describe('field validation', () => {
  describe('format helpers', () => {
    it('accepts IPv4 and IPv6 addresses', () => {
      expect(isIp('10.0.0.1')).toBe(true);
      expect(isIp('255.255.255.255')).toBe(true);
      expect(isIp('256.1.1.1')).toBe(false);
      expect(isIp('10.0.0')).toBe(false);
      expect(isIPv6('2001:db8::1')).toBe(true);
      expect(isIPv6('::1')).toBe(true);
      expect(isIPv6('::ffff:10.0.0.1')).toBe(true);
      expect(isIPv6('2001:db8:0:0:0:0:0:1')).toBe(true);
      expect(isIPv6('2001:db8:::1')).toBe(false);
      expect(isIPv6('1:2:3:4:5:6:7:8:9')).toBe(false);
      expect(isIPv6('gggg::1')).toBe(false);
    });

    it('checks CIDR prefixes per address family', () => {
      expect(isCidr('10.20.0.0/16')).toBe(true);
      expect(isCidr('10.20.0.0/33')).toBe(false);
      expect(isCidr('2001:db8::/32')).toBe(true);
      expect(isCidr('2001:db8::/129')).toBe(false);
      expect(isCidr('10.0.0.0')).toBe(false);
      expect(isCidr('10.0.0.0/8/1')).toBe(false);
    });

    it('accepts only http(s) URLs', () => {
      expect(isUrl('https://example.com/path?q=1')).toBe(true);
      expect(isUrl('http://localhost:8000')).toBe(true);
      expect(isUrl('ftp://example.com')).toBe(false);
      expect(isUrl('javascript:alert(1)')).toBe(false);
      expect(isUrl('example.com')).toBe(false);
    });

    it('rejects impossible dates', () => {
      expect(isValidDate('2026-02-28')).toBe(true);
      expect(isValidDate('2028-02-29')).toBe(true);
      expect(isValidDate('2026-02-30')).toBe(false);
      expect(isValidDate('2026-13-01')).toBe(false);
      expect(isValidDate('26-01-01')).toBe(false);
    });

    it('treats null, blank strings and empty lists as empty', () => {
      expect(isEmptyValue(null)).toBe(true);
      expect(isEmptyValue(undefined)).toBe(true);
      expect(isEmptyValue('  ')).toBe(true);
      expect(isEmptyValue([])).toBe(true);
      expect(isEmptyValue(0)).toBe(false);
      expect(isEmptyValue(false)).toBe(false);
    });

    it('compiles anchored regexes and tolerates invalid patterns', () => {
      expect(compileRegex('[A-Z]{3}')?.test('ABC')).toBe(true);
      expect(compileRegex('[A-Z]{3}')?.test('ABCD')).toBe(false);
      expect(compileRegex('(')).toBeNull();
    });
  });

  describe('validateFieldValue', () => {
    it('enforces required', () => {
      expect(validateFieldValue(f('string', { required: true }), '')).toEqual({ key: 'required' });
      expect(validateFieldValue(f('string', { required: true }), null)).toEqual({ key: 'required' });
      expect(validateFieldValue(f('string'), null)).toBeNull();
      expect(validateFieldValue(f('bool', { required: true }), false)).toBeNull();
    });

    it('validates numbers with min and max', () => {
      expect(validateFieldValue(f('int'), 3)).toBeNull();
      expect(validateFieldValue(f('int'), 3.5)).toEqual({ key: 'int' });
      expect(validateFieldValue(f('int'), '3')).toEqual({ key: 'int' });
      expect(validateFieldValue(f('int', { min: 1, max: 10 }), 0)).toEqual({ key: 'min', params: { min: 1 } });
      expect(validateFieldValue(f('int', { min: 1, max: 10 }), 11)).toEqual({ key: 'max', params: { max: 10 } });
      expect(validateFieldValue(f('decimal', { min: 0 }), 0.5)).toBeNull();
      expect(validateFieldValue(f('decimal'), Number.NaN)).toEqual({ key: 'decimal' });
    });

    it('validates string formats per type', () => {
      expect(validateFieldValue(f('ip'), '10.0.0.1')).toBeNull();
      expect(validateFieldValue(f('ip'), 'nope')).toEqual({ key: 'ip' });
      expect(validateFieldValue(f('mac'), '00:1a:2b:3c:4d:5e')).toBeNull();
      expect(validateFieldValue(f('mac'), '00:1a:2b')).toEqual({ key: 'mac' });
      expect(validateFieldValue(f('fqdn'), 'host.example.com')).toBeNull();
      expect(validateFieldValue(f('fqdn'), 'not a host')).toEqual({ key: 'fqdn' });
      expect(validateFieldValue(f('email'), 'a@b.ch')).toBeNull();
      expect(validateFieldValue(f('email'), 'a@b')).toEqual({ key: 'email' });
      expect(validateFieldValue(f('semver'), '1.2.3-rc.1+build.5')).toBeNull();
      expect(validateFieldValue(f('semver'), '1.2')).toEqual({ key: 'semver' });
      expect(validateFieldValue(f('url'), 'https://x.ch')).toBeNull();
      expect(validateFieldValue(f('cidr'), '10.0.0.0/24')).toBeNull();
      expect(validateFieldValue(f('date'), '2026-12-04')).toBeNull();
      expect(validateFieldValue(f('date'), '04.12.2026')).toEqual({ key: 'date' });
      expect(validateFieldValue(f('datetime'), '2026-12-04T10:15:00Z')).toBeNull();
      expect(validateFieldValue(f('datetime'), 'yesterday')).toEqual({ key: 'datetime' });
    });

    it('applies the field regex to string values', () => {
      const serial = f('string', { regex: '[A-Z0-9]{8}' });
      expect(validateFieldValue(serial, 'AB12CD34')).toBeNull();
      expect(validateFieldValue(serial, 'ab12')).toEqual({ key: 'regex', params: { regex: '[A-Z0-9]{8}' } });
      // An invalid pattern never blocks input; the server is authoritative.
      expect(validateFieldValue(f('string', { regex: '(' }), 'x')).toBeNull();
    });

    it('validates enums and multi enums against their values', () => {
      const os = f('enum', { values: ['Windows 11', 'macOS'] });
      expect(validateFieldValue(os, 'macOS')).toBeNull();
      expect(validateFieldValue(os, 'Linux')?.key).toBe('enum');
      const multi = f('multi_enum', { values: ['a', 'b'] });
      expect(validateFieldValue(multi, ['a', 'b'])).toBeNull();
      expect(validateFieldValue(multi, ['a', 'c'])?.key).toBe('enum');
      expect(validateFieldValue(multi, 'a')?.key).toBe('enum');
    });

    it('validates money as amount plus ISO currency', () => {
      const m = f('money', { min: 0 });
      expect(validateFieldValue(m, { amount: 1200.5, currency: 'CHF' })).toBeNull();
      expect(validateFieldValue(m, { amount: null, currency: 'CHF' })).toEqual({ key: 'moneyAmount' });
      expect(validateFieldValue(m, { amount: 10, currency: 'chf' })).toEqual({ key: 'currency' });
      expect(validateFieldValue(m, { amount: -1, currency: 'EUR' })).toEqual({ key: 'min', params: { min: 0 } });
      expect(validateFieldValue(m, 12)).toEqual({ key: 'money' });
    });

    it('requires references to be ids', () => {
      expect(validateFieldValue(f('asset_ref'), '0193a1b2-0000-7000-8000-000000000001')).toBeNull();
      expect(validateFieldValue(f('asset_ref'), 42)).toEqual({ key: 'reference' });
      expect(validateFieldValue(f('principal_ref'), '')).toBeNull();
    });

    it('validates every item of many fields and reports the position', () => {
      const sources = f('cidr', { many: true, required: true });
      expect(validateFieldValue(sources, ['10.0.0.0/8', '192.168.1.0/24'])).toBeNull();
      expect(validateFieldValue(sources, [])).toEqual({ key: 'required' });
      expect(validateFieldValue(sources, ['10.0.0.0/8', 'bad'])).toEqual({ key: 'cidr', params: { index: 2 } });
      expect(validateFieldValue(sources, ['10.0.0.0/8', ''])).toEqual({ key: 'listItemEmpty', params: { index: 2 } });
      expect(validateFieldValue(sources, '10.0.0.0/8')).toEqual({ key: 'list' });
    });
  });

  it('wraps the validation as an Angular validator', () => {
    const control = new FormControl<unknown>('nope', { validators: [fieldValidator(f('ip', { required: true }))] });
    expect(control.errors).toEqual({ field: { key: 'ip' } });
    control.setValue('2001:db8::1');
    expect(control.errors).toBeNull();
    control.setValue(null);
    expect(control.errors).toEqual({ field: { key: 'required' } });
  });
});
