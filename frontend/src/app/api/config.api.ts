import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions } from './http';
import { ConfigStatus } from './models';

/** Config as code (`assetra.yaml`): status for administrators. */
@Injectable({ providedIn: 'root' })
export class ConfigApi {
  private readonly http = inject(ApiHttp);

  /** Any admin permission; 403 for everyone else, 404 on backends before 1.1. */
  status(opts?: CallOptions): Promise<ConfigStatus> {
    return this.http.get('/admin/config-status', undefined, opts);
  }
}
