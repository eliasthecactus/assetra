import { computed, inject, Injectable } from '@angular/core';
import { Session } from '../../core/auth/session.service';
import { iconClass } from '../../core/catalog.service';
import { I18n } from '../../core/i18n/i18n.service';
import { ReviewCount } from '../../features/connectors/review-count.service';

export interface NavItem {
  label: string;
  route: string;
  icon: string;
  /** All permissions required to see the entry. */
  permissions: string[];
  section: 'main' | 'modules' | 'admin';
  keywords?: string;
  /** Highlight only on this exact route (another entry lives below it). */
  exact?: boolean;
  /** Count shown next to the label (e.g. open review queue proposals). */
  badge?: number;
  /** Rendered indented below the previous entry. */
  child?: boolean;
}

/**
 * Pages of a module that the frontend ships even when the module's UI manifest does not list them
 * (shown only while the module is enabled; a manifest entry for the same route wins).
 */
const MODULE_PAGES: Record<string, { route: string; icon: string; permission: string; labelKey: string }[]> = {
  isms: [{ route: '/isms/approvals', icon: 'check-square', permission: 'isms:read', labelKey: 'modules.isms.approvals' }],
};

/** Label key of a module menu entry: `modules.<id>.menu` for `/<id>`, else `modules.<id>.<last route segment>`. */
export function moduleLabelKey(moduleId: string, route: string): string {
  const segments = route.split('/').filter(Boolean);
  return segments.length <= 1 ? `modules.${moduleId}.menu` : `modules.${moduleId}.${segments.at(-1)}`;
}

const CORE_ITEMS: (Omit<NavItem, 'label'> & { labelKey: string })[] = [
  { labelKey: 'nav.assets', route: '/assets', icon: 'pi pi-box', permissions: ['assets:read'], section: 'main' },
  { labelKey: 'nav.types', route: '/types', icon: 'pi pi-sitemap', permissions: ['types:read'], section: 'main' },
  { labelKey: 'nav.import', route: '/import', icon: 'pi pi-upload', permissions: ['assets:import'], section: 'main' },
  { labelKey: 'nav.connectors', route: '/connectors', icon: 'pi pi-sync', permissions: ['connectors:read'], section: 'main' },
  { labelKey: 'nav.reviewQueue', route: '/connectors/review', icon: 'pi pi-inbox', permissions: ['connectors:read'], section: 'main', child: true },
  { labelKey: 'nav.settings', route: '/admin/settings', icon: 'pi pi-cog', permissions: ['admin.auth:manage'], section: 'admin' },
  { labelKey: 'nav.authSources', route: '/admin/auth-sources', icon: 'pi pi-key', permissions: ['admin.auth:manage'], section: 'admin' },
  { labelKey: 'nav.roles', route: '/admin/roles', icon: 'pi pi-id-card', permissions: ['admin.roles:manage'], section: 'admin' },
  { labelKey: 'nav.users', route: '/admin/users', icon: 'pi pi-users', permissions: ['admin.users:manage'], section: 'admin' },
  { labelKey: 'nav.serviceAccounts', route: '/admin/service-accounts', icon: 'pi pi-server', permissions: ['admin.users:manage'], section: 'admin' },
  { labelKey: 'nav.organisation', route: '/admin/organisation', icon: 'pi pi-building', permissions: ['org:write'], section: 'admin' },
  { labelKey: 'nav.modules', route: '/admin/modules', icon: 'pi pi-th-large', permissions: ['admin.modules:manage'], section: 'admin' },
  { labelKey: 'nav.audit', route: '/admin/audit', icon: 'pi pi-history', permissions: ['audit:read'], section: 'admin' },
  { labelKey: 'nav.jobs', route: '/admin/jobs', icon: 'pi pi-clock', permissions: ['admin.jobs:read'], section: 'admin' },
];

/** Navigation entries visible to the current principal: core pages plus enabled modules' UI manifests. */
@Injectable({ providedIn: 'root' })
export class Navigation {
  private readonly session = inject(Session);
  private readonly i18n = inject(I18n);
  private readonly reviewCount = inject(ReviewCount);

  readonly items = computed<NavItem[]>(() => {
    this.i18n.lang();
    const open = this.reviewCount.open();
    const core: NavItem[] = CORE_ITEMS.map(({ labelKey, ...item }) => ({
      ...item,
      label: this.i18n.t(labelKey),
      ...(item.route === '/connectors/review' && open ? { badge: open } : {}),
    }));
    const modules: NavItem[] = this.session
      .modules()
      .filter((m) => m.enabled)
      .flatMap((m) => {
        const menu = m.ui.menu ?? [];
        const extra = (MODULE_PAGES[m.id] ?? [])
          .filter((p) => !menu.some((e) => e.route === p.route))
          .map((p) => ({ label: this.i18n.t(p.labelKey), route: p.route, icon: p.icon, permission: p.permission }));
        return [...menu, ...extra].map((entry) => ({
          label: this.i18n.tOr(moduleLabelKey(m.id, entry.route), entry.label),
          route: entry.route,
          icon: iconClass(entry.icon),
          permissions: entry.permission ? [entry.permission] : [],
          section: 'modules' as const,
          keywords: m.name,
        }));
      });
    const visible = [...core, ...modules].filter((i) => this.session.has(...i.permissions));
    return visible.map((i) => (visible.some((o) => o.route.startsWith(`${i.route}/`)) ? { ...i, exact: true } : i));
  });
}
