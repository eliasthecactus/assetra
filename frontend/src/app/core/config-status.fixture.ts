import { ConfigStatus } from '../api/models';

/** `GET /admin/config-status` answers for tests. */
export function configStatus(overrides: Partial<ConfigStatus> = {}): ConfigStatus {
  return {
    enabled: true,
    path: '/etc/assetra/assetra.yaml',
    sha256: '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef',
    applied_at: '2026-12-05T10:00:00Z',
    error: null,
    managed: {
      settings: ['base_url'],
      modules: ['isms'],
      auth_sources: ['entra'],
      roles: ['auditor'],
      org_units: ['IT'],
      tags: ['pci'],
      types: ['printer'],
      relation_types: ['backs_up'],
      connectors: ['tls-internal'],
    },
    ...overrides,
  };
}

export const DISABLED_CONFIG: ConfigStatus = {
  enabled: false,
  path: null,
  sha256: null,
  applied_at: null,
  error: null,
  managed: { settings: [], modules: [], auth_sources: [], roles: [], org_units: [], tags: [], types: [], relation_types: [], connectors: [] },
};
