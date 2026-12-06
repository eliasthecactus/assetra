import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions, ifMatch, QueryValue } from './http';
import {
  Asset,
  AssetCreate,
  AssetSources,
  AssetPatch,
  BulkOperation,
  BulkResult,
  ChangeEvent,
  Impact,
  Items,
  LockChange,
  Page,
  RelationCreate,
  RelationView,
} from './models';

export interface AssetQuery {
  type?: string | null;
  status?: string | null;
  owner?: string | null;
  org_unit?: string | null;
  location?: string | null;
  tag?: string | null;
  criticality?: string | null;
  /** Since 1.2. */
  stale?: boolean | null;
  /** Since 1.2: connector instance id. */
  connector?: string | null;
  q?: string | null;
  filter?: string | null;
  include_deleted?: boolean | null;
  sort?: string | null;
  fields?: string[] | null;
  limit?: number;
  cursor?: string | null;
  /** `attr.<field>` equality filters */
  attrs?: Record<string, string>;
}

@Injectable({ providedIn: 'root' })
export class AssetsApi {
  private readonly http = inject(ApiHttp);

  private query(q: AssetQuery): Record<string, QueryValue> {
    const { attrs, ...rest } = q;
    const out: Record<string, QueryValue> = { ...rest };
    for (const [k, v] of Object.entries(attrs ?? {})) out[`attr.${k}`] = v;
    return out;
  }

  list(q: AssetQuery, opts?: CallOptions): Promise<Page<Asset>> {
    return this.http.get('/assets', this.query(q), opts);
  }

  get(id: string, opts?: CallOptions): Promise<Asset> {
    return this.http.get(`/assets/${encodeURIComponent(id)}`, undefined, opts);
  }

  create(body: AssetCreate, opts?: CallOptions): Promise<Asset> {
    return this.http.post('/assets', body, opts);
  }

  update(id: string, version: number, body: AssetPatch, opts?: CallOptions): Promise<Asset> {
    return this.http.patch(`/assets/${encodeURIComponent(id)}`, body, {
      ...opts,
      headers: { ...opts?.headers, ...ifMatch(version) },
    });
  }

  delete(id: string, reason?: string, purge = false, opts?: CallOptions): Promise<unknown> {
    return this.http.delete(`/assets/${encodeURIComponent(id)}`, { reason, purge: purge || null }, opts);
  }

  restore(id: string): Promise<Asset> {
    return this.http.post(`/assets/${encodeURIComponent(id)}/restore`, {});
  }

  relations(id: string): Promise<Items<RelationView>> {
    return this.http.get(`/assets/${encodeURIComponent(id)}/relations`);
  }

  addRelation(id: string, body: RelationCreate, opts?: CallOptions): Promise<RelationView> {
    return this.http.post(`/assets/${encodeURIComponent(id)}/relations`, body, opts);
  }

  removeRelation(relationId: string, reason?: string): Promise<unknown> {
    return this.http.delete(`/relations/${encodeURIComponent(relationId)}`, { reason });
  }

  impact(id: string, depth = 3, opts?: CallOptions): Promise<Impact> {
    return this.http.get(`/assets/${encodeURIComponent(id)}/impact`, { depth }, opts);
  }

  history(id: string, cursor?: string | null, limit = 50, opts?: CallOptions): Promise<Page<ChangeEvent>> {
    return this.http.get(`/assets/${encodeURIComponent(id)}/history`, { cursor, limit }, opts);
  }

  bulk(operations: BulkOperation[], reason?: string, opts?: CallOptions): Promise<BulkResult> {
    return this.http.post('/assets:bulk', { operations, reason: reason || undefined }, opts);
  }

  /** Since 1.2: connector links, field provenance and stale state. */
  sources(id: string, opts?: CallOptions): Promise<AssetSources> {
    return this.http.get(`/assets/${encodeURIComponent(id)}/sources`, undefined, opts);
  }

  /** Since 1.2: locks or unlocks fields against connectors (no If-Match, the version does not change). */
  locks(id: string, body: LockChange, opts?: CallOptions): Promise<Asset> {
    return this.http.post(`/assets/${encodeURIComponent(id)}/locks`, body, opts);
  }

  exportUrl(format: 'csv' | 'json', q: { type?: string | null; filter?: string | null; q?: string | null }): string {
    return this.http.url('/export', { format, type: q.type, filter: q.filter, q: q.q });
  }
}
