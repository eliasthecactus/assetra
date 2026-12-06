import {
  activeFilterCount,
  combinedFilter,
  DEFAULT_LIMIT,
  emptyListState,
  listStateToParams,
  listStateToQuery,
  listStateToView,
  nextSort,
  parseListState,
  quoteValue,
  sameQuery,
  viewToListState,
} from './list-state';

describe('list state <-> URL', () => {
  it('parses query params including attribute filters, columns and paging', () => {
    const state = parseListState({
      type: 'laptop',
      status: 'in_use',
      owner: 'me',
      q: 'mac',
      filter: 'attr.encryption != "BitLocker"',
      sort: '-updated_at',
      cols: 'status, attr.os,,owner',
      limit: '100',
      include_deleted: 'true',
      'attr.os': 'Windows 11',
      'attr.': 'ignored',
      unknown: 'ignored',
    });
    expect(state.type).toBe('laptop');
    expect(state.status).toBe('in_use');
    expect(state.owner).toBe('me');
    expect(state.q).toBe('mac');
    expect(state.filter).toBe('attr.encryption != "BitLocker"');
    expect(state.sort).toBe('-updated_at');
    expect(state.columns).toEqual(['status', 'attr.os', 'owner']);
    expect(state.limit).toBe(100);
    expect(state.include_deleted).toBe(true);
    expect(state.attrs).toEqual({ os: 'Windows 11' });
  });

  it('drops invalid sort values and page sizes', () => {
    const state = parseListState({ sort: '-status', limit: '7' });
    expect(state.sort).toBeNull();
    expect(state.limit).toBe(DEFAULT_LIMIT);
    expect(parseListState({ sort: 'password' }).sort).toBeNull();
  });

  it('serializes only non-default values', () => {
    expect(listStateToParams(emptyListState())).toEqual({});
    const params = listStateToParams({
      ...emptyListState(),
      type: 'server',
      q: '',
      sort: 'name',
      columns: ['status', 'attr.cpu'],
      attrs: { os: 'Linux', cpu: '8' },
    });
    expect(params).toEqual({ type: 'server', sort: 'name', cols: 'status,attr.cpu', 'attr.cpu': '8', 'attr.os': 'Linux' });
  });

  it('round-trips through the URL', () => {
    const state = {
      ...emptyListState(),
      type: 'vm',
      status: 'in_repair',
      org_unit: 'ou-1',
      tag: 'pci',
      criticality: 'high',
      filter: 'name ~ db',
      include_deleted: true,
      sort: '-name',
      columns: ['owner'],
      attrs: { guest_os: 'Debian 12' },
      limit: 200,
      view: 'v1',
    };
    expect(parseListState(listStateToParams(state))).toEqual(state);
  });

  it('builds the API query with attribute filters and cursor', () => {
    const state = parseListState({ type: 'laptop', 'attr.os': 'macOS', include_deleted: 'false' });
    expect(listStateToQuery(state, 'c2')).toEqual({
      type: 'laptop',
      status: null,
      owner: null,
      org_unit: null,
      location: null,
      tag: null,
      criticality: null,
      stale: null,
      connector: null,
      q: null,
      filter: null,
      include_deleted: null,
      sort: null,
      attrs: { os: 'macOS' },
      limit: DEFAULT_LIMIT,
      cursor: 'c2',
    });
  });

  it('combines simple filters and the expression into one export filter', () => {
    expect(combinedFilter(emptyListState())).toBeNull();
    expect(combinedFilter({ ...emptyListState(), filter: 'type:laptop OR type:desktop' })).toBe(
      'type:laptop OR type:desktop',
    );
    const state = {
      ...emptyListState(),
      status: 'in_use',
      org_unit: 'Finance Dept',
      attrs: { os: 'Windows 11' },
      filter: 'type:laptop OR type:desktop',
    };
    expect(combinedFilter(state)).toBe(
      'status:in_use AND org_unit:"Finance Dept" AND attr.os:"Windows 11" AND (type:laptop OR type:desktop)',
    );
  });

  it('quotes values that are not bare words', () => {
    expect(quoteValue('in_use')).toBe('in_use');
    expect(quoteValue('a@b.ch')).toBe('a@b.ch');
    expect(quoteValue('two words')).toBe('"two words"');
    expect(quoteValue('say "hi"')).toBe('"say \\"hi\\""');
    expect(quoteValue('OR')).toBe('"OR"');
  });

  it('cycles sort asc → desc → none (desc only where the API allows it)', () => {
    expect(nextSort(null, 'name')).toBe('name');
    expect(nextSort('name', 'name')).toBe('-name');
    expect(nextSort('-name', 'name')).toBeNull();
    expect(nextSort('name', 'status')).toBe('status');
    expect(nextSort('status', 'status')).toBeNull();
    expect(nextSort(null, 'owner')).toBeNull();
  });

  it('converts to and from saved views', () => {
    const state = { ...parseListState({ type: 'laptop', cols: 'status', 'attr.os': 'macOS', sort: 'name' }) };
    const query = listStateToView(state);
    expect(query).toEqual({ type: 'laptop', sort: 'name', columns: ['status'], attrs: { os: 'macOS' } });
    const back = viewToListState(query, 'view-1', 100);
    expect(back).toEqual({ ...state, view: 'view-1', limit: 100 });
  });

  it('counts active filters (free text excluded)', () => {
    expect(activeFilterCount(parseListState({ q: 'x' }))).toBe(0);
    expect(activeFilterCount(parseListState({ type: 'a', status: 'b', 'attr.c': 'd', include_deleted: 'true' }))).toBe(4);
  });

  it('parses, serializes and queries the stale and connector filters (1.2)', () => {
    const state = parseListState({ stale: 'true', connector: 'tls-internal' });
    expect(state.stale).toBe('true');
    expect(state.connector).toBe('tls-internal');
    expect(listStateToParams(state)).toEqual({ stale: 'true', connector: 'tls-internal' });
    expect(listStateToQuery(state)).toMatchObject({ stale: true, connector: 'tls-internal' });
    expect(listStateToQuery(parseListState({ stale: 'false' })).stale).toBe(false);
    expect(listStateToQuery(emptyListState()).stale).toBeNull();
    expect(parseListState({ stale: 'yes' }).stale).toBeNull();
    expect(combinedFilter(state)).toBe('stale:true AND connector:tls-internal');
    expect(activeFilterCount(state)).toBe(2);
    expect(sameQuery(emptyListState(), { ...emptyListState(), stale: 'true' })).toBe(false);
  });

  it('keeps the stale and connector filters in saved views', () => {
    const state = parseListState({ type: 'certificate', stale: 'true', connector: 'tls-internal' });
    const query = listStateToView(state);
    expect(query).toMatchObject({ type: 'certificate', stale: 'true', connector: 'tls-internal' });
    expect(viewToListState(query, 'v2')).toMatchObject({ stale: 'true', connector: 'tls-internal', view: 'v2' });
    expect(viewToListState({ ...query, stale: 'bogus' }, 'v2').stale).toBeNull();
  });

  it('reloads only for changes that affect the rows', () => {
    const base = parseListState({ type: 'laptop', sort: 'name' });
    expect(sameQuery(base, { ...base, columns: ['status'], view: 'v1' })).toBe(true);
    expect(sameQuery(base, { ...base, attrs: { os: 'macOS' } })).toBe(false);
    expect(sameQuery(base, { ...base, sort: '-name' })).toBe(false);
    expect(sameQuery(base, { ...base, limit: 100 })).toBe(false);
  });
});
