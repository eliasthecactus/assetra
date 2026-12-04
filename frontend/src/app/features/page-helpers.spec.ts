import { AssetType, Impact, ModuleInfo, RelationType } from '../api/models';
import { impactRows } from './assets/impact-panel.component';
import { relationChoices, typeAllowed } from './assets/relations-panel.component';
import { safeNext } from './login/login.page';
import { dependencyId, withDependencies, withoutDependants } from './setup/setup.page';

describe('safeNext (login redirect target)', () => {
  it('keeps same-origin paths', () => {
    expect(safeNext('/assets?type=laptop')).toBe('/assets?type=laptop');
    expect(safeNext('/admin/users')).toBe('/admin/users');
  });

  it('rejects open redirects and loops', () => {
    for (const bad of [null, undefined, '', 'https://evil.example', '//evil.example', '/\\evil.example', 'assets', '/login?next=/x', '/setup']) {
      expect(safeNext(bad), String(bad)).toBe('/assets');
    }
  });
});

const mod = (id: string, depends_on: string[] = []): ModuleInfo => ({
  id,
  name: id,
  version: '1.0.0',
  description: '',
  depends_on,
  default_enabled: false,
  enabled: false,
  ui: {},
});

describe('setup module selection', () => {
  const modules = [mod('assets_it', ['core>=1.0']), mod('assets_net', ['assets_it >= 1.0']), mod('isms'), mod('net_ipam', ['assets_net'])];

  it('reads the module id of a dependency spec', () => {
    expect(dependencyId('core>=1.0')).toBe('core');
    expect(dependencyId('assets_it >= 1.0')).toBe('assets_it');
    expect(dependencyId('isms')).toBe('isms');
  });

  it('adds transitive dependencies that are modules', () => {
    expect([...withDependencies(['net_ipam'], modules)].sort()).toEqual(['assets_it', 'assets_net', 'net_ipam']);
    expect([...withDependencies(['isms'], modules)]).toEqual(['isms']);
  });

  it('removes transitive dependants', () => {
    const selected = ['assets_it', 'assets_net', 'net_ipam', 'isms'];
    expect([...withoutDependants(selected, 'assets_it', modules)]).toEqual(['isms']);
    expect([...withoutDependants(selected, 'net_ipam', modules)].sort()).toEqual(['assets_it', 'assets_net', 'isms']);
  });
});

const rt = (key: string, from_types: string[], to_types: string[]): RelationType => ({
  key,
  name: `${key} name`,
  inverse_name: `${key} inverse`,
  from_types,
  to_types,
  cardinality: 'many_to_many',
  propagates_protection: false,
  module: null,
  editable: true,
});

describe('relation choices', () => {
  const laptop = { key: 'laptop', lineage: ['device', 'endpoint', 'laptop'] } as unknown as AssetType;

  it('allows a type through its lineage, and everything when unrestricted', () => {
    expect(typeAllowed(['device'], laptop, 'laptop')).toBe(true);
    expect(typeAllowed(['server'], laptop, 'laptop')).toBe(false);
    expect(typeAllowed([], laptop, 'laptop')).toBe(true);
    expect(typeAllowed(['laptop'], undefined, 'laptop')).toBe(true);
  });

  it('offers outgoing relations by name and incoming ones by inverse name', () => {
    const choices = relationChoices(
      [rt('runs_on', ['application'], ['device']), rt('uses', ['endpoint'], ['application']), rt('member_of', ['server'], ['cluster'])],
      laptop,
      'laptop',
    );
    expect(choices.map((c) => [c.id, c.label, c.direction, c.targetTypes])).toEqual([
      ['in:runs_on', 'runs_on inverse', 'in', ['application']],
      ['out:uses', 'uses name', 'out', ['application']],
    ]);
  });
});

describe('impact rows', () => {
  it('splits dependencies and dependents, ordered by depth and name, with the relations involved', () => {
    const node = (id: string, side: 'root' | 'dependency' | 'dependent', depth: number) => ({
      id,
      name: id.toUpperCase(),
      type_key: 'server',
      status: 'active',
      criticality: null,
      side,
      depth,
    });
    const impact: Impact = {
      nodes: [node('root', 'root', 0), node('db', 'dependency', 2), node('vm', 'dependency', 1), node('app', 'dependent', 1)],
      edges: [
        { id: 'e1', type_key: 'runs_on', from_id: 'root', to_id: 'vm', label: 'runs on' },
        { id: 'e2', type_key: 'uses', from_id: 'vm', to_id: 'db', label: 'uses' },
        { id: 'e3', type_key: 'uses', from_id: 'app', to_id: 'root', label: 'uses' },
      ],
    };
    const rows = impactRows(impact);
    expect(rows.dependencies.map((r) => [r.node.id, r.via])).toEqual([
      ['vm', ['runs on', 'uses']],
      ['db', ['uses']],
    ]);
    expect(rows.dependents.map((r) => [r.node.id, r.via])).toEqual([['app', ['uses']]]);
  });
});
