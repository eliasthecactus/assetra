import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions, ifMatch } from './http';
import { AssetType, AssetTypeCreate, AssetTypePatch, Items, RelationType, RelationTypeWrite } from './models';

@Injectable({ providedIn: 'root' })
export class TypesApi {
  private readonly http = inject(ApiHttp);

  list(includeDisabled = false): Promise<Items<AssetType>> {
    return this.http.get('/types', { include_disabled: includeDisabled });
  }

  get(key: string): Promise<AssetType> {
    return this.http.get(`/types/${encodeURIComponent(key)}`);
  }

  create(body: AssetTypeCreate, opts?: CallOptions): Promise<AssetType> {
    return this.http.post('/types', body, opts);
  }

  update(key: string, version: number, body: AssetTypePatch, opts?: CallOptions): Promise<AssetType> {
    return this.http.patch(`/types/${encodeURIComponent(key)}`, body, {
      ...opts,
      headers: ifMatch(version),
    });
  }

  delete(key: string): Promise<unknown> {
    return this.http.delete(`/types/${encodeURIComponent(key)}`);
  }

  relationTypes(): Promise<Items<RelationType>> {
    return this.http.get('/relation-types');
  }

  createRelationType(body: RelationTypeWrite, opts?: CallOptions): Promise<RelationType> {
    return this.http.post('/relation-types', body, opts);
  }

  updateRelationType(key: string, body: RelationTypeWrite, opts?: CallOptions): Promise<RelationType> {
    return this.http.patch(`/relation-types/${encodeURIComponent(key)}`, body, opts);
  }

  deleteRelationType(key: string): Promise<unknown> {
    return this.http.delete(`/relation-types/${encodeURIComponent(key)}`);
  }
}
