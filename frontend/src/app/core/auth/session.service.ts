import { computed, inject, Injectable, signal } from '@angular/core';
import { Router } from '@angular/router';
import { AuthApi, MetaApi, SetupApi } from '../../api/auth.api';
import { Me, ModuleInfo } from '../../api/models';

/** Current principal, its permissions and the enabled modules' UI manifests. */
@Injectable({ providedIn: 'root' })
export class Session {
  private readonly meta = inject(MetaApi);
  private readonly authApi = inject(AuthApi);
  private readonly setupApi = inject(SetupApi);
  private readonly router = inject(Router);

  readonly me = signal<Me | null>(null);
  readonly modules = signal<ModuleInfo[]>([]);
  readonly loggedIn = computed(() => this.me() !== null);
  private readonly permissions = computed(() => new Set(this.me()?.permissions ?? []));
  private loading: Promise<Me | null> | null = null;
  private setupRequired: boolean | null = null;

  /** Loads `/meta/me` once (or again with `force`); `null` when not logged in. */
  ensureLoaded(force = false): Promise<Me | null> {
    if (force || !this.loading) {
      this.loading = this.fetch();
    }
    return this.loading;
  }

  private async fetch(): Promise<Me | null> {
    try {
      const me = await this.meta.me({ silent: true });
      this.me.set(me);
      await this.reloadModules();
      return me;
    } catch {
      this.me.set(null);
      this.modules.set([]);
      return null;
    }
  }

  async reloadModules(): Promise<void> {
    const res = await this.meta.modules();
    this.modules.set(res.items);
  }

  /**
   * Reloads the principal and the modules after a module was enabled or disabled: wildcard grants
   * (`*`, `isms.*`) are expanded against the permission catalog of the enabled modules, so the
   * effective permissions change too. Keeps the current state when the reload fails.
   */
  async refresh(): Promise<void> {
    const me = await this.meta.me({ silent: true });
    this.me.set(me);
    this.loading = Promise.resolve(me);
    await this.reloadModules();
  }

  /** Called after login/setup verification returned a fresh `Me`. */
  async signedIn(me: Me): Promise<void> {
    this.me.set(me);
    this.loading = Promise.resolve(me);
    await this.reloadModules();
  }

  /** True when the principal holds every given permission. */
  has(...perms: string[]): boolean {
    const set = this.permissions();
    return perms.every((p) => set.has(p));
  }

  hasAny(perms: string[]): boolean {
    const set = this.permissions();
    return perms.length === 0 || perms.some((p) => set.has(p));
  }

  moduleEnabled(id: string): boolean {
    return this.modules().some((m) => m.id === id && m.enabled);
  }

  async isSetupRequired(): Promise<boolean> {
    if (this.setupRequired === false) return false;
    try {
      const status = await this.setupApi.status();
      this.setupRequired = status.required;
    } catch {
      // 410 gone: setup locked forever.
      this.setupRequired = false;
    }
    return this.setupRequired;
  }

  markSetupDone(): void {
    this.setupRequired = false;
  }

  async logout(): Promise<void> {
    try {
      await this.authApi.logout();
    } finally {
      this.clear();
      await this.router.navigateByUrl('/login');
    }
  }

  /** Forget the session locally (expired cookie, logout). */
  clear(): void {
    this.me.set(null);
    this.modules.set([]);
    this.loading = Promise.resolve(null);
  }
}
