import { computed, inject, Injectable } from '@angular/core';
import { Session } from '../../core/auth/session.service';
import { iconClass } from '../../core/catalog.service';
import { I18n } from '../../core/i18n/i18n.service';

export interface NavItem {
  label: string;
  route: string;
  icon: string;
  /** All permissions required to see the entry. */
  permissions: string[];
  section: 'main' | 'modules' | 'admin';
  keywords?: string;
}

const CORE_ITEMS: (Omit<NavItem, 'label'> & { labelKey: string })[] = [
  { labelKey: 'nav.assets', route: '/assets', icon: 'pi pi-box', permissions: ['assets:read'], section: 'main' },
  { labelKey: 'nav.types', route: '/types', icon: 'pi pi-sitemap', permissions: ['types:read'], section: 'main' },
  { labelKey: 'nav.import', route: '/import', icon: 'pi pi-upload', permissions: ['assets:import'], section: 'main' },
  { labelKey: 'nav.settings', route: '/admin/settings', icon: 'pi pi-cog', permissions: ['admin.auth:manage'], section: 'admin' },
  { labelKey: 'nav.authSources', route: '/admin/auth-sources', icon: 'pi pi-key', permissions: ['admin.auth:manage'], section: 'admin' },
  { labelKey: 'nav.roles', route: '/admin/roles', icon: 'pi pi-id-card', permissions: ['admin.roles:manage'], section: 'admin' },
  { labelKey: 'nav.users', route: '/admin/users', icon: 'pi pi-users', permissions: ['admin.users:manage'], section: 'admin' },
  { labelKey: 'nav.serviceAccounts', route: '/admin/service-accounts', icon: 'pi pi-server', permissions: ['admin.users:manage'], section: 'admin' },
  { labelKey: 'nav.organisation', route: '/admin/organisation', icon: 'pi pi-building', permissions: ['org:write'], section: 'admin' },
  { labelKey: 'nav.modules', route: '/admin/modules', icon: 'pi pi-th-large', permissions: ['admin.modules:manage'], section: 'admin' },
  { labelKey: 'nav.audit', route: '/admin/audit', icon: 'pi pi-history', permissions: ['audit:read'], section: 'admin' },
];

/** Navigation entries visible to the current principal: core pages plus enabled modules' UI manifests. */
@Injectable({ providedIn: 'root' })
export class Navigation {
  private readonly session = inject(Session);
  private readonly i18n = inject(I18n);

  readonly items = computed<NavItem[]>(() => {
    this.i18n.lang();
    const core: NavItem[] = CORE_ITEMS.map(({ labelKey, ...item }) => ({ ...item, label: this.i18n.t(labelKey) }));
    const modules: NavItem[] = this.session
      .modules()
      .filter((m) => m.enabled)
      .flatMap((m) =>
        (m.ui.menu ?? []).map((entry) => ({
          label: this.i18n.tOr(`modules.${m.id}.menu`, entry.label),
          route: entry.route,
          icon: iconClass(entry.icon),
          permissions: entry.permission ? [entry.permission] : [],
          section: 'modules' as const,
          keywords: m.name,
        })),
      );
    return [...core, ...modules].filter((i) => this.session.has(...i.permissions));
  });
}
