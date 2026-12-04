import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import {
  ImportResult,
  Items,
  OrgUnit,
  PrincipalKind,
  PrincipalRef,
  SavedView,
  SavedViewQuery,
  SearchHit,
  TagInfo,
} from './models';

@Injectable({ providedIn: 'root' })
export class DirectoryApi {
  private readonly http = inject(ApiHttp);

  search(q: string, types: string[] = [], limit = 20): Promise<Items<SearchHit>> {
    return this.http.get('/search', { q, types, limit }, { silent: true });
  }

  principals(q: string, kind?: PrincipalKind, limit = 20): Promise<Items<PrincipalRef>> {
    return this.http.get('/principals', { q, kind, limit }, { silent: true });
  }

  /** Resolves principals by id (`ids` ignores `q` and `limit`). */
  principalsByIds(ids: string[]): Promise<Items<PrincipalRef>> {
    return this.http.get('/principals', { ids }, { silent: true });
  }

  orgUnits(): Promise<Items<OrgUnit>> {
    return this.http.get('/org-units');
  }

  createOrgUnit(body: { name: string; kind?: string; parent_id?: string | null }): Promise<OrgUnit> {
    return this.http.post('/org-units', body);
  }

  updateOrgUnit(id: string, body: { name?: string; kind?: string; parent_id?: string | null }): Promise<OrgUnit> {
    return this.http.patch(`/org-units/${encodeURIComponent(id)}`, body);
  }

  deleteOrgUnit(id: string): Promise<unknown> {
    return this.http.delete(`/org-units/${encodeURIComponent(id)}`);
  }

  tags(): Promise<Items<TagInfo>> {
    return this.http.get('/tags');
  }

  views(): Promise<Items<SavedView>> {
    return this.http.get('/views');
  }

  createView(body: { name: string; query: SavedViewQuery; shared?: boolean }): Promise<SavedView> {
    return this.http.post('/views', body);
  }

  updateView(id: string, body: { name?: string; query?: SavedViewQuery; shared?: boolean }): Promise<SavedView> {
    return this.http.patch(`/views/${encodeURIComponent(id)}`, body);
  }

  deleteView(id: string): Promise<unknown> {
    return this.http.delete(`/views/${encodeURIComponent(id)}`);
  }
}

export interface ImportRequest {
  file: File;
  type_key: string;
  format: 'csv' | 'json';
  mapping: Record<string, string>;
  mode: 'create' | 'upsert';
  match_on: string;
  dry_run: boolean;
}

@Injectable({ providedIn: 'root' })
export class ImportApi {
  private readonly http = inject(ApiHttp);

  run(req: ImportRequest, opts?: CallOptions): Promise<ImportResult> {
    const form = new FormData();
    form.set('file', req.file, req.file.name);
    form.set('type_key', req.type_key);
    form.set('format', req.format);
    form.set('mapping', JSON.stringify(req.mapping));
    form.set('mode', req.mode);
    form.set('match_on', req.match_on);
    form.set('dry_run', String(req.dry_run));
    return this.http.upload('/import', form, opts);
  }
}
