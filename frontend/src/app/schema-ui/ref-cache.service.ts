import { inject, Injectable } from '@angular/core';
import { ApiHttp } from '../api/http';
import { Asset, Items, PrincipalRef } from '../api/models';

/** Resolves display names for `asset_ref` / `principal_ref` values, cached per session. */
@Injectable({ providedIn: 'root' })
export class RefCache {
  private readonly http = inject(ApiHttp);
  private readonly assets = new Map<string, Promise<string>>();
  private readonly principals = new Map<string, Promise<PrincipalRef | null>>();

  rememberAsset(id: string, name: string): void {
    this.assets.set(id, Promise.resolve(name));
  }

  rememberPrincipal(p: PrincipalRef): void {
    this.principals.set(p.id, Promise.resolve(p));
  }

  assetName(id: string): Promise<string> {
    let name = this.assets.get(id);
    if (!name) {
      name = this.http
        .get<Asset>(`/assets/${encodeURIComponent(id)}`, { fields: 'name' }, { silent: true })
        .then((a) => a.name)
        .catch(() => id);
      this.assets.set(id, name);
    }
    return name;
  }

  principal(id: string): Promise<PrincipalRef | null> {
    let p = this.principals.get(id);
    if (!p) {
      p = this.http
        .get<Items<PrincipalRef>>('/principals', { ids: id }, { silent: true })
        .then((r) => r.items.find((x) => x.id === id) ?? null)
        .catch(() => null);
      this.principals.set(id, p);
    }
    return p;
  }
}
