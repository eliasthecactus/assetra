import { computed, inject, Injectable, signal } from '@angular/core';
import { ConfigApi } from '../api/config.api';
import { ConfigManagedKind, ConfigStatus } from '../api/models';

/** One identifier of an object, or several, any of which may be listed as managed. */
export type ManagedKey = string | null | undefined | readonly (string | null | undefined)[];

/** Sections whose identities the server compares case-insensitively (tag names, org unit paths). */
const FOLDED: ReadonlySet<ConfigManagedKind> = new Set(['tags', 'org_units']);

function fold(kind: ConfigManagedKind, key: string): string {
  return FOLDED.has(kind) ? key.split(/\s+/).filter(Boolean).join(' ').toLowerCase() : key;
}

/**
 * Config-as-code status (`assetra.yaml`) for the admin pages. Each admin page calls `load()` when it opens,
 * so the status is fetched once per visit (concurrent calls share the request). Callers without an admin
 * permission (403) and older backends without the endpoint (404) get no status: no badges, no panel.
 */
@Injectable({ providedIn: 'root' })
export class ConfigStatusService {
  private readonly api = inject(ConfigApi);
  private pending: Promise<void> | null = null;

  /** Last loaded status; null when unknown, forbidden or not supported by the backend. */
  readonly status = signal<ConfigStatus | null>(null);
  /** `assetra.yaml` is in use on this instance. */
  readonly enabled = computed(() => this.status()?.enabled === true);

  load(): Promise<void> {
    this.pending ??= this.fetch().finally(() => (this.pending = null));
    return this.pending;
  }

  private async fetch(): Promise<void> {
    try {
      this.status.set(await this.api.status({ silent: true }));
    } catch {
      // 403 (not an admin), 404 (backend before 1.1) or any other failure: behave as if disabled.
      this.status.set(null);
    }
  }

  /**
   * True when `assetra.yaml` defines the object of `kind` identified by `key` (any of the given keys).
   * Keys: setting field names, module ids, auth source ids, role/type/relation type keys, tag names and
   * org unit paths (`IT/Infrastructure`); tags and org units compare case-insensitively.
   */
  isManaged(kind: ConfigManagedKind, key: ManagedKey): boolean {
    const status = this.status();
    if (!status?.enabled) return false;
    const list = (status.managed?.[kind] ?? []).map((k) => fold(kind, k));
    if (!list.length) return false;
    const keys = typeof key === 'string' ? [key] : (key ?? []);
    return keys.some((k) => !!k && list.includes(fold(kind, k)));
  }

  /** Managed names of `kind` (empty when disabled). */
  managed(kind: ConfigManagedKind): string[] {
    const status = this.status();
    return status?.enabled ? (status.managed?.[kind] ?? []) : [];
  }
}
