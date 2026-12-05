import { AssetType, EffectiveField } from '../../api/models';
import {
  autoMatch,
  formatOf,
  matchOnOptions,
  normalizeHeader,
  parseCsv,
  parseCsvHeader,
  parseJsonKeys,
  targetOptions,
} from './import-mapping';

function field(name: string, extra: Partial<EffectiveField> = {}): EffectiveField {
  return { name, type: 'string', inherited_from: 'laptop', custom: false, ...extra };
}

const laptop: AssetType = {
  key: 'laptop',
  name: 'Laptop',
  description: '',
  icon: 'desktop',
  parent_key: 'endpoint',
  module: 'assets-it',
  is_abstract: false,
  version: 1,
  fields: {},
  custom_fields: {},
  effective_fields: [
    field('serial_number', { label: 'Serial number', unique: true }),
    field('os', { label: 'Operating system', type: 'enum', values: ['Windows 11', 'macOS'] }),
    field('purchase_date', { type: 'date' }),
    field('entra_device_id', { unique: true }),
  ],
  statuses: [],
  lineage: ['laptop', 'endpoint', 'device'],
  subtypes: [],
  editable: false,
  enabled: true,
  asset_count: 0,
};

describe('normalizeHeader', () => {
  it('ignores case, separators and BOM', () => {
    expect(normalizeHeader('\uFEFF Owner E-Mail ')).toBe('owneremail');
    expect(normalizeHeader('org_unit')).toBe('orgunit');
    expect(normalizeHeader('Org-Unit')).toBe('orgunit');
  });
});

describe('autoMatch', () => {
  it('maps exact core and attribute names', () => {
    expect(autoMatch(['name', 'status', 'serial_number', 'tags'], laptop)).toEqual({
      name: 'name',
      status: 'status',
      serial_number: 'attr.serial_number',
      tags: 'tags',
    });
  });

  it('is case and format insensitive', () => {
    expect(autoMatch(['NAME', 'Org Unit', 'Serial-Number', 'purchaseDate'], laptop)).toEqual({
      NAME: 'name',
      'Org Unit': 'org_unit',
      'Serial-Number': 'attr.serial_number',
      purchaseDate: 'attr.purchase_date',
    });
  });

  it('matches field labels', () => {
    expect(autoMatch(['Operating System'], laptop)).toEqual({ 'Operating System': 'attr.os' });
  });

  it('applies synonyms', () => {
    expect(autoMatch(['Hostname', 'owner_email', 'Department', 'tag', 'Site'], laptop)).toEqual({
      Hostname: 'name',
      owner_email: 'owner',
      Department: 'org_unit',
      tag: 'tags',
      Site: 'location',
    });
  });

  it('understands the attr. prefix and only maps it to attributes', () => {
    expect(autoMatch(['attr.os', 'attr_serial_number', 'attr.name'], laptop)).toEqual({
      'attr.os': 'attr.os',
      attr_serial_number: 'attr.serial_number',
      'attr.name': '',
    });
  });

  it('never maps two columns to the same target', () => {
    expect(autoMatch(['name', 'Hostname', 'Name'], laptop)).toEqual({ name: 'name', Hostname: '', Name: '' });
  });

  it('skips unknown and ignored columns', () => {
    expect(autoMatch(['type_key', 'colour', 'version', 'created_at'], laptop)).toEqual({
      type_key: '',
      colour: '',
      version: '',
      created_at: '',
    });
  });

  it('maps a column named id to the id target (as in an export file)', () => {
    expect(autoMatch(['id', 'type_key', 'name', 'attr.serial_number'], laptop)).toEqual({
      id: 'id',
      type_key: '',
      name: 'name',
      'attr.serial_number': 'attr.serial_number',
    });
    expect(autoMatch(['ID'], null)).toEqual({ ID: 'id' });
  });

  it('does not guess the id from similar columns', () => {
    expect(autoMatch(['uuid', 'asset_id', 'attr.id'], laptop)).toEqual({ uuid: '', asset_id: '', 'attr.id': '' });
  });

  it('prefers an attribute named like a synonym over the synonym', () => {
    const withHost: AssetType = { ...laptop, effective_fields: [...laptop.effective_fields, field('hostname')] };
    expect(autoMatch(['hostname'], withHost)).toEqual({ hostname: 'attr.hostname' });
  });

  it('works without a type (core targets only)', () => {
    expect(autoMatch(['name', 'os'], null)).toEqual({ name: 'name', os: '' });
  });
});

describe('targetOptions / matchOnOptions', () => {
  it('lists core targets then attributes', () => {
    const values = targetOptions(laptop).map((o) => o.value);
    expect(values.slice(0, 8)).toEqual([
      'id',
      'name',
      'status',
      'owner',
      'org_unit',
      'location',
      'criticality',
      'tags',
    ]);
    expect(values).toContain('attr.purchase_date');
  });

  it('offers id, name and unique attributes for match_on', () => {
    expect(matchOnOptions(laptop)).toEqual(['id', 'name', 'attr.serial_number', 'attr.entra_device_id']);
  });
});

describe('CSV parsing', () => {
  it('reads the header row', () => {
    expect(parseCsvHeader('name,status,attr.os\nA,in_use,macOS\n')).toEqual(['name', 'status', 'attr.os']);
  });

  it('handles quotes, escaped quotes and embedded commas', () => {
    expect(parseCsvHeader('"name","Owner, email","say ""hi"""\n')).toEqual(['name', 'Owner, email', 'say "hi"']);
  });

  it('strips a BOM and handles CRLF', () => {
    expect(parseCsvHeader('\uFEFFname,status\r\nA,in_use\r\n')).toEqual(['name', 'status']);
    expect(parseCsv('a,b\r\n1,2\r\n')).toEqual([
      ['a', 'b'],
      ['1', '2'],
    ]);
  });

  it('keeps line breaks inside quoted fields and respects the record limit', () => {
    expect(parseCsv('name,notes\nA,"line 1\nline 2"\nB,x\n', 2)).toEqual([
      ['name', 'notes'],
      ['A', 'line 1\nline 2'],
    ]);
  });

  it('returns no columns for an empty file', () => {
    expect(parseCsvHeader('')).toEqual([]);
  });
});

describe('JSON parsing', () => {
  it('collects the union of keys in order of appearance', () => {
    expect(parseJsonKeys('[{"name":"A","status":"in_use"},{"name":"B","attr.os":"macOS"}]')).toEqual([
      'name',
      'status',
      'attr.os',
    ]);
  });

  it('accepts an {items: [...]} envelope', () => {
    expect(parseJsonKeys('{"items":[{"name":"A"}]}')).toEqual(['name']);
  });

  it('rejects anything but a list of objects', () => {
    expect(() => parseJsonKeys('{"name":"A"}')).toThrow();
    expect(() => parseJsonKeys('[1,2]')).toThrow();
    expect(() => parseJsonKeys('not json')).toThrow();
  });

  it('derives the format from the file name', () => {
    expect(formatOf('assets.JSON')).toBe('json');
    expect(formatOf('assets.csv')).toBe('csv');
  });
});
