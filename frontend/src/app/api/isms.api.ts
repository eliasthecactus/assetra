import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import { IsmsOverview, IsmsScaleLevel, Protection, ProtectionWrite } from './models';

@Injectable({ providedIn: 'root' })
export class IsmsApi {
  private readonly http = inject(ApiHttp);

  scale(): Promise<{ levels: IsmsScaleLevel[] }> {
    return this.http.get('/isms/scale');
  }

  protection(assetId: string): Promise<Protection> {
    return this.http.get(`/isms/assets/${encodeURIComponent(assetId)}/protection`);
  }

  setProtection(assetId: string, body: ProtectionWrite, opts?: CallOptions): Promise<Protection> {
    return this.http.put(`/isms/assets/${encodeURIComponent(assetId)}/protection`, body, opts);
  }

  overview(): Promise<IsmsOverview> {
    return this.http.get('/isms/overview');
  }
}
