import { AssetQuery } from '../api/assets.api';
import { SavedViewQuery } from '../api/models';

/**
 * Everything that defines an asset list view. It is mirrored 1:1 into the URL query string,
 * so every filtered, sorted list is a shareable link.
 */
export interface ListState {
  type: string | null;
  status: string | null;
  owner: string | null;
  org_unit: string | null;
  location: string | null;
  tag: string | null;
  criticality: string | null;
  /** Since 1.2: `true` / `false` (connector staleness); null = any. */
  stale: string | null;
  /** Since 1.2: connector instance id. */
  connector: string | null;
  q: string | null;
  filter: string | null;
  include_deleted: boolean;
  sort: string | null;
  /** Visible columns (`name`, `status`, `attr.os`, ...); `null` = defaults. */
  columns: string[] | null;
  /** `attr.<field>=value` equality filters. */
  attrs: Record<string, string>;
  limit: number;
  /** Id of the saved view the state was loaded from (informational). */
  view: string | null;
}

export const PAGE_SIZES = [25, 50, 100, 200];
export const DEFAULT_LIMIT = 50;

/** Accepted `GET /assets?sort=` values (descending only for name and timestamps). */
export const SORTS = new Set([
  'name',
  '-name',
  'updated_at',
  '-updated_at',
  'created_at',
  '-created_at',
  'type_key',
  'status',
  'criticality',
]);

/** Next sort value when a column header is activated: asc → desc (where allowed) → none. */
export function nextSort(current: string | null, column: string): string | null {
  if (current === column) return SORTS.has(`-${column}`) ? `-${column}` : null;
  if (current === `-${column}`) return null;
  return SORTS.has(column) ? column : null;
}

const SIMPLE_KEYS = ['type', 'status', 'owner', 'org_unit', 'location', 'tag', 'criticality', 'stale', 'connector', 'q', 'filter'] as const;
type SimpleKey = (typeof SIMPLE_KEYS)[number];

export function emptyListState(): ListState {
  return {
    type: null,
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
    include_deleted: false,
    sort: null,
    columns: null,
    attrs: {},
    limit: DEFAULT_LIMIT,
    view: null,
  };
}

type RawParams = Record<string, string | string[] | null | undefined>;

function first(v: string | string[] | null | undefined): string | null {
  const s = Array.isArray(v) ? v[0] : v;
  return s === undefined || s === null || s.trim() === '' ? null : s;
}

/** Router query params → list state (unknown keys ignored, invalid values dropped). */
export function parseListState(params: RawParams): ListState {
  const state = emptyListState();
  for (const key of SIMPLE_KEYS) state[key] = first(params[key]);
  if (state.stale !== 'true' && state.stale !== 'false') state.stale = null;
  state.include_deleted = first(params['include_deleted']) === 'true';
  const sort = first(params['sort']);
  state.sort = sort && SORTS.has(sort) ? sort : null;
  const cols = first(params['cols']);
  state.columns = cols
    ? cols
        .split(',')
        .map((c) => c.trim())
        .filter(Boolean)
    : null;
  const limit = Number(first(params['limit']));
  state.limit = PAGE_SIZES.includes(limit) ? limit : DEFAULT_LIMIT;
  state.view = first(params['view']);
  for (const [key, value] of Object.entries(params)) {
    if (!key.startsWith('attr.')) continue;
    const name = key.slice(5);
    const v = first(value);
    if (name && v !== null) state.attrs[name] = v;
  }
  return state;
}

/** List state → router query params (only non-default values, so URLs stay short). */
export function listStateToParams(state: ListState): Record<string, string> {
  const out: Record<string, string> = {};
  for (const key of SIMPLE_KEYS) {
    const v = state[key];
    if (v !== null && v !== '') out[key] = v;
  }
  if (state.include_deleted) out['include_deleted'] = 'true';
  if (state.sort) out['sort'] = state.sort;
  if (state.columns?.length) out['cols'] = state.columns.join(',');
  if (state.limit !== DEFAULT_LIMIT) out['limit'] = String(state.limit);
  if (state.view) out['view'] = state.view;
  for (const name of Object.keys(state.attrs).sort()) out[`attr.${name}`] = state.attrs[name];
  return out;
}

/** List state → `GET /assets` query. */
export function listStateToQuery(state: ListState, cursor: string | null = null): AssetQuery {
  return {
    type: state.type,
    status: state.status,
    owner: state.owner,
    org_unit: state.org_unit,
    location: state.location,
    tag: state.tag,
    criticality: state.criticality,
    stale: state.stale === 'true' ? true : state.stale === 'false' ? false : null,
    connector: state.connector,
    q: state.q,
    filter: state.filter,
    include_deleted: state.include_deleted || null,
    sort: state.sort,
    attrs: { ...state.attrs },
    limit: state.limit,
    cursor,
  };
}

/** Quotes a filter-expression value unless it is a bare word. */
export function quoteValue(value: string): string {
  return /^[\w.@:/-]+$/.test(value) && !/^(AND|OR|NOT)$/i.test(value) ? value : `"${value.replace(/(["\\])/g, '\\$1')}"`;
}

/**
 * One filter expression equivalent to the list's simple filters plus its own expression.
 * Used for exports (`/export` only takes `type`, `filter` and `q`).
 */
export function combinedFilter(state: ListState): string | null {
  const terms: string[] = [];
  const simple: [string, string | null][] = [
    ['status', state.status],
    ['owner', state.owner],
    ['org_unit', state.org_unit],
    ['location', state.location],
    ['tag', state.tag],
    ['criticality', state.criticality],
    ['stale', state.stale],
    ['connector', state.connector],
  ];
  for (const [field, value] of simple) if (value) terms.push(`${field}:${quoteValue(value)}`);
  for (const name of Object.keys(state.attrs).sort()) terms.push(`attr.${name}:${quoteValue(state.attrs[name])}`);
  if (state.filter?.trim()) terms.push(terms.length ? `(${state.filter.trim()})` : state.filter.trim());
  return terms.length ? terms.join(' AND ') : null;
}

/** List state → saved view query (no paging, no view id). */
export function listStateToView(state: ListState): SavedViewQuery {
  const query: SavedViewQuery = {};
  for (const key of SIMPLE_KEYS) if (state[key]) query[key] = state[key];
  if (state.include_deleted) query.include_deleted = true;
  if (state.sort) query.sort = state.sort;
  if (state.columns?.length) query.columns = state.columns;
  if (Object.keys(state.attrs).length) query.attrs = { ...state.attrs };
  return query;
}

/** Saved view query → list state. */
export function viewToListState(query: SavedViewQuery, viewId: string | null, limit = DEFAULT_LIMIT): ListState {
  const state = emptyListState();
  for (const key of SIMPLE_KEYS) {
    const v = query[key as SimpleKey];
    state[key] = typeof v === 'string' && v ? v : null;
  }
  if (state.stale !== 'true' && state.stale !== 'false') state.stale = null;
  state.include_deleted = query.include_deleted === true;
  state.sort = query.sort && SORTS.has(query.sort) ? query.sort : null;
  state.columns = query.columns?.length ? [...query.columns] : null;
  state.attrs = { ...(query.attrs ?? {}) };
  state.limit = limit;
  state.view = viewId;
  return state;
}

/** True when both states load the same rows (columns and the selected view do not matter). */
export function sameQuery(a: ListState, b: ListState): boolean {
  return JSON.stringify(listStateToQuery(a)) === JSON.stringify(listStateToQuery(b));
}

/** Number of active filters (for badges). */
export function activeFilterCount(state: ListState): number {
  return (
    SIMPLE_KEYS.filter((k) => k !== 'q' && !!state[k]).length +
    Object.keys(state.attrs).length +
    (state.include_deleted ? 1 : 0)
  );
}
