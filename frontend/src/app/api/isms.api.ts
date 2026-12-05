import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import {
  ChangeRequestStatus,
  IsmsChangeRequest,
  IsmsOverview,
  IsmsScaleLevel,
  Page,
  Protection,
  ProtectionSaveResult,
  ProtectionWrite,
  UnclassifiedAsset,
} from './models';

export interface ChangeRequestQuery {
  status?: ChangeRequestStatus | null;
  asset_id?: string | null;
  limit?: number;
  cursor?: string | null;
}

@Injectable({ providedIn: 'root' })
export class IsmsApi {
  private readonly http = inject(ApiHttp);

  scale(): Promise<{ levels: IsmsScaleLevel[] }> {
    return this.http.get('/isms/scale');
  }

  protection(assetId: string, opts?: CallOptions): Promise<Protection> {
    return this.http.get(`/isms/assets/${encodeURIComponent(assetId)}/protection`, undefined, opts);
  }

  /**
   * Sets the protection requirements. Lowering a crown jewel is not applied but held as a change
   * request for a second person (202); everything else is applied directly (200).
   */
  async setProtection(assetId: string, body: ProtectionWrite, opts?: CallOptions): Promise<ProtectionSaveResult> {
    const res = await this.http.putWithStatus<Protection | IsmsChangeRequest>(
      `/isms/assets/${encodeURIComponent(assetId)}/protection`,
      body,
      opts,
    );
    return res.status === 202
      ? { kind: 'requested', request: res.body as IsmsChangeRequest }
      : { kind: 'applied', protection: res.body as Protection };
  }

  overview(): Promise<IsmsOverview> {
    return this.http.get('/isms/overview');
  }

  /** Live primary assets without any rating (the ones counted in `unclassified_primary`), by name. */
  unclassifiedPrimary(query: { limit?: number; cursor?: string | null } = {}): Promise<Page<UnclassifiedAsset>> {
    return this.http.get('/isms/unclassified-primary', { limit: query.limit, cursor: query.cursor });
  }

  changeRequests(query: ChangeRequestQuery = {}, opts?: CallOptions): Promise<Page<IsmsChangeRequest>> {
    return this.http.get(
      '/isms/change-requests',
      { status: query.status, asset_id: query.asset_id, limit: query.limit, cursor: query.cursor },
      opts,
    );
  }

  changeRequest(id: string, opts?: CallOptions): Promise<IsmsChangeRequest> {
    return this.http.get(`/isms/change-requests/${encodeURIComponent(id)}`, undefined, opts);
  }

  approve(id: string, comment: string | null, opts?: CallOptions): Promise<IsmsChangeRequest> {
    return this.http.post(`/isms/change-requests/${encodeURIComponent(id)}/approve`, { comment }, opts);
  }

  /** `comment` is required by the server (1..4000 characters). */
  reject(id: string, comment: string, opts?: CallOptions): Promise<IsmsChangeRequest> {
    return this.http.post(`/isms/change-requests/${encodeURIComponent(id)}/reject`, { comment }, opts);
  }

  /** Requester only. */
  withdraw(id: string, comment: string | null, opts?: CallOptions): Promise<IsmsChangeRequest> {
    return this.http.post(`/isms/change-requests/${encodeURIComponent(id)}/withdraw`, { comment }, opts);
  }
}
