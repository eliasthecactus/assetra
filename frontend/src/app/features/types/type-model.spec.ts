import { AssetType } from '../../api/models';
import {
  buildTypeTree,
  cleanFieldDef,
  fromDrafts,
  RANGE_TYPES,
  splitTypeErrors,
  statusProblem,
  validateDraft,
} from './type-model';

function type(key: string, parent: string | null, enabled = true): AssetType {
  return {
    key,
    name: key.toUpperCase(),
    description: '',
    icon: 'box',
    parent_key: parent,
    module: null,
    is_abstract: false,
    version: 1,
    fields: {},
    custom_fields: {},
    effective_fields: [],
    statuses: [],
    lineage: [key],
    subtypes: [],
    editable: true,
    enabled,
    asset_count: 0,
  };
}

describe('cleanFieldDef', () => {
  it('drops options that do not apply to the type', () => {
    expect(
      cleanFieldDef({ type: 'int', values: ['a'], regex: 'x', min: 1, max: 5, ref_type: 'laptop', label: ' ', many: false }),
    ).toEqual({ type: 'int', min: 1, max: 5, sensitivity: 'internal' });
    expect(cleanFieldDef({ type: 'enum', values: [' a ', '', 'b'], required: true })).toEqual({
      type: 'enum',
      values: ['a', 'b'],
      required: true,
      sensitivity: 'internal',
    });
  });

  it('keeps declaration order when building the fields record', () => {
    const fields = fromDrafts([
      { name: 'b', def: { type: 'string' } },
      { name: 'a', def: { type: 'date', notify_before_days: 30 } },
    ]);
    expect(Object.keys(fields)).toEqual(['b', 'a']);
    expect(fields['a'].notify_before_days).toBe(30);
  });
});

describe('validateDraft', () => {
  it('checks name pattern and uniqueness', () => {
    expect(validateDraft({ name: 'Bad Name', def: { type: 'string' } }, [])['name']).toBe('namePattern');
    expect(validateDraft({ name: 'serial', def: { type: 'string' } }, ['serial'])['name']).toBe('nameTaken');
    expect(validateDraft({ name: 'serial', def: { type: 'string' } }, ['other'])).toEqual({});
  });

  it('requires enum values, a valid regex and min <= max', () => {
    expect(validateDraft({ name: 'os', def: { type: 'enum', values: [] } }, [])['values']).toBe('valuesRequired');
    expect(validateDraft({ name: 'os', def: { type: 'enum', values: ['a', 'a'] } }, [])['values']).toBe('valuesDuplicate');
    expect(validateDraft({ name: 'code', def: { type: 'string', regex: '([a-z' } }, [])['regex']).toBe('regexInvalid');
    expect(validateDraft({ name: 'ram', def: { type: 'int', min: 8, max: 4 } }, [])['max']).toBe('minMax');
  });

  it('validates the default against the definition', () => {
    expect(validateDraft({ name: 'os', def: { type: 'enum', values: ['a'], default: 'b' } }, [])['default']).toBe(
      'defaultInvalid',
    );
    expect(validateDraft({ name: 'os', def: { type: 'enum', values: ['a'], default: 'a' } }, [])).toEqual({});
  });
});

describe('splitTypeErrors', () => {
  it('assigns field paths to fields and the rest to metadata', () => {
    expect(
      splitTypeErrors({ 'fields.os.values': 'empty', 'custom_fields.x': 'bad', key: 'taken', '': 'general' }),
    ).toEqual({ fields: { os: 'values: empty', x: 'bad' }, meta: { key: 'taken', '': 'general' } });
  });
});

describe('buildTypeTree', () => {
  it('nests by parent, sorts by name and marks disabled types', () => {
    const tree = buildTypeTree([type('laptop', 'device'), type('device', null), type('desktop', 'device', false)]);
    expect(tree.map((n) => n.key)).toEqual(['device']);
    expect(tree[0].children?.map((n) => n.key)).toEqual(['desktop', 'laptop']);
    expect(tree[0].children?.[0].styleClass).toBe('type-disabled');
  });
});

describe('min / max', () => {
  it('are kept for int and decimal only (the server rejects them on money)', () => {
    expect([...RANGE_TYPES].sort()).toEqual(['decimal', 'int']);
    expect(cleanFieldDef({ type: 'decimal', min: 0, max: 1.5 })).toEqual({ type: 'decimal', min: 0, max: 1.5, sensitivity: 'internal' });
    expect(cleanFieldDef({ type: 'money', min: 0, max: 100 })).toEqual({ type: 'money', sensitivity: 'internal' });
  });

  it('are not validated for money fields', () => {
    expect(validateDraft({ name: 'price', def: { type: 'money', min: 10, max: 1 } }, [])).toEqual({});
    expect(validateDraft({ name: 'ports', def: { type: 'int', min: 10, max: 1 } }, [])).toEqual({ max: 'minMax' });
  });
});

describe('statusProblem (server rule ^[a-z][a-z0-9_]{0,39}$)', () => {
  it('accepts keys up to 40 characters', () => {
    expect(statusProblem('in_use')).toBeNull();
    expect(statusProblem('a'.repeat(40))).toBeNull();
    expect(statusProblem('')).toBeNull();
  });

  it('reports keys longer than 40 characters separately from pattern errors', () => {
    expect(statusProblem('a'.repeat(41))).toBe('statusTooLong');
    expect(statusProblem('In-Use')).toBe('statusPattern');
    expect(statusProblem('1st')).toBe('statusPattern');
  });
});
