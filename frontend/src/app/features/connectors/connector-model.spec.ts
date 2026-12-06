import { AssetType } from '../../api/models';
import { connector, TLS_KIND } from './connector.fixture';
import { buildPatch, defaultMatchRules, draftOf, matchFieldOptions, newDraft, validateMatchRules } from './connector-model';

describe('connector model', () => {
  it('starts a new draft from the kind defaults', () => {
    const d = newDraft(TLS_KIND);
    expect(d).toMatchObject({ enabled: true, mode: 'apply', schedule: '0 */6 * * *', timeout_seconds: 600, stale_after_runs: 3, stale_guard_percent: 50, match_rules: null });
    expect(defaultMatchRules(TLS_KIND)).toEqual({ certificate: [['serial']] });
  });

  it('patches only what changed', () => {
    const c = connector();
    expect(buildPatch(c, draftOf(c), null, {})).toEqual({});
    expect(buildPatch(c, { ...draftOf(c), name: '  DMZ certs ' }, null, {})).toEqual({ name: 'DMZ certs' });
    expect(buildPatch(c, { ...draftOf(c), stale_after_runs: null, schedule: null }, null, {})).toEqual({ stale_after_runs: null, schedule: null });
  });

  it('sends config, secrets and match rules only when they change (they need a re-authentication)', () => {
    const c = connector({ secrets_set: ['client_key'] });
    const d = draftOf(c);
    expect(buildPatch(c, d, null, {})).not.toHaveProperty('config');
    expect(buildPatch(c, d, { endpoints: [{ host: 'b.example.ch', port: 443 }] }, {})).toEqual({ config: { endpoints: [{ host: 'b.example.ch', port: 443 }] } });
    expect(buildPatch(c, d, null, { client_key: null })).toEqual({ secrets: { client_key: null } });
    expect(buildPatch(c, { ...d, match_rules: { certificate: [['serial'], ['name']] } }, null, {})).toEqual({
      match_rules: { certificate: [['serial'], ['name']] },
    });
    const custom = connector({ match_rules: { certificate: [['serial']] } });
    expect(buildPatch(custom, { ...draftOf(custom), match_rules: null }, null, {})).toEqual({ match_rules: null });
  });

  it('validates match rules: 1 to 4 distinct fields', () => {
    expect(validateMatchRules({ certificate: [['serial'], ['name', 'issuer']] })).toEqual({});
    expect(validateMatchRules({ certificate: [[], ['a', 'b', 'c', 'd', 'e'], ['a', 'a']] })).toEqual({
      'match_rules.certificate.0': 'matchRuleEmpty',
      'match_rules.certificate.1': 'matchRuleTooMany',
      'match_rules.certificate.2': 'matchRuleDuplicate',
    });
  });

  it('offers name and unique-capable single-value attributes as match fields', () => {
    const type = {
      key: 'certificate',
      effective_fields: [
        { name: 'serial', type: 'string', label: 'Serial' },
        { name: 'notes', type: 'text', label: 'Notes' },
        { name: 'sans', type: 'fqdn', many: true, label: 'SANs' },
        { name: 'valid', type: 'bool', label: 'Valid' },
        { name: 'fingerprint', type: 'string', label: 'Fingerprint' },
      ],
    } as unknown as AssetType;
    const options = matchFieldOptions(TLS_KIND.targets[0], type).map((o) => o.value);
    expect(options).toEqual(['name', 'serial', 'fingerprint']);
    // Without type information: the target's writable fields; keys already in use stay selectable.
    expect(matchFieldOptions(TLS_KIND.targets[0], undefined, [['legacy_id']]).map((o) => o.value)).toEqual([
      'name',
      'serial',
      'not_after',
      'issuer',
      'legacy_id',
    ]);
  });
});
