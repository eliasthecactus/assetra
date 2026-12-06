import { HttpErrorResponse } from '@angular/common/http';
import {
  ConnectorInstance,
  ConnectorKind,
  ConnectorProposal,
  ConnectorRun,
  ConnectorRunSummary,
  RunCounts,
} from '../../api/models';

/* Test data shaped like the 1.2 contract examples (conn_tls). Used by specs only. */

export function counts(overrides: Partial<RunCounts> = {}): RunCounts {
  return {
    seen: 0,
    matched: 0,
    created: 0,
    updated: 0,
    unchanged: 0,
    proposed: 0,
    skipped: 0,
    errors: 0,
    warnings: 0,
    stale: 0,
    unstale: 0,
    relations_created: 0,
    relations_removed: 0,
    fields_locked: 0,
    fields_conflicting: 0,
    ...overrides,
  };
}

export const TLS_KIND: ConnectorKind = {
  key: 'conn_tls',
  name: 'TLS certificates',
  description: 'Reads the certificate chain of TLS endpoints.',
  module: 'conn_tls',
  version: '1.0.0',
  available: true,
  config_schema: {
    type: 'object',
    required: ['endpoints'],
    properties: {
      endpoints: {
        type: 'array',
        title: 'Endpoints',
        minItems: 1,
        items: {
          type: 'object',
          required: ['host'],
          properties: {
            host: { type: 'string', format: 'host', title: 'Host' },
            port: { type: 'integer', minimum: 1, maximum: 65535, default: 443, title: 'Port' },
          },
        },
      },
      verify: { type: 'boolean', default: true, title: 'Verify chain' },
    },
  },
  secrets_schema: {
    type: 'object',
    properties: { client_key: { type: 'string', format: 'pem', writeOnly: true, title: 'Client key' } },
  },
  targets: [
    {
      type_key: 'certificate',
      type_name: 'Certificate',
      fields: ['name', 'serial', 'not_after', 'issuer'],
      create_only: ['status'],
      match_rules: [['serial']],
      relations: ['installed_on'],
    },
  ],
  default_schedule: '0 */6 * * *',
  default_timeout_seconds: 600,
  supports_test: true,
  supports_partial: true,
  outbound_summary: 'Connects to the configured endpoints.',
};

export function runSummary(overrides: Partial<ConnectorRunSummary> = {}): ConnectorRunSummary {
  return {
    id: 'run-1',
    status: 'succeeded',
    dry_run: false,
    partial: false,
    queued_at: '2026-12-05T10:00:00Z',
    started_at: '2026-12-05T10:00:01Z',
    finished_at: '2026-12-05T10:00:05Z',
    counts: counts({ seen: 3, created: 2, updated: 1 }),
    ...overrides,
  };
}

export function connector(overrides: Partial<ConnectorInstance> = {}): ConnectorInstance {
  return {
    id: 'tls-dmz',
    kind: 'conn_tls',
    kind_name: 'TLS certificates',
    kind_available: true,
    module: 'conn_tls',
    name: 'DMZ certificates',
    description: '',
    enabled: true,
    mode: 'apply',
    schedule: '0 */6 * * *',
    timezone: 'Europe/Zurich',
    next_run_at: '2026-12-05T12:00:00Z',
    stale_after_runs: 3,
    stale_guard_percent: 50,
    timeout_seconds: 600,
    match_rules: null,
    effective_match_rules: { certificate: [['serial']] },
    config: { endpoints: [{ host: 'mail.example.ch', port: 443 }], verify: true },
    secrets_set: [],
    outbound: { hosts: [], endpoints: ['mail.example.ch:443'], dns_servers: [], dynamic: null },
    last_run: runSummary(),
    last_success_at: '2026-12-05T10:00:05Z',
    active_run: null,
    stats: { links: 2, stale: 0, open_proposals: 0 },
    created_at: '2026-12-01T08:00:00Z',
    created_by: null,
    updated_at: '2026-12-01T08:00:00Z',
    updated_by: null,
    version: 3,
    ...overrides,
  };
}

export function run(overrides: Partial<ConnectorRun> = {}): ConnectorRun {
  return {
    id: 'run-1',
    connector_id: 'tls-dmz',
    connector_name: 'DMZ certificates',
    kind: 'conn_tls',
    status: 'succeeded',
    dry_run: false,
    partial: false,
    scope: null,
    trigger: 'manual',
    triggered_by: null,
    job_run_id: null,
    queued_at: '2026-12-05T10:00:00Z',
    started_at: '2026-12-05T10:00:01Z',
    finished_at: '2026-12-05T10:00:05Z',
    duration_ms: 4000,
    counts: counts({ seen: 3, created: 2, updated: 1 }),
    stale_phase: 'applied',
    failed_scopes: [],
    error: null,
    items_total: 0,
    items_truncated: false,
    log_total: 0,
    log_truncated: false,
    ...overrides,
  };
}

export function proposal(overrides: Partial<ConnectorProposal> = {}): ConnectorProposal {
  return {
    id: 'p1',
    connector: { id: 'tls-dmz', name: 'DMZ certificates', kind: 'conn_tls' },
    kind: 'create',
    status: 'open',
    type_key: 'certificate',
    type_name: 'Certificate',
    external_id: 'sha256:aa',
    name: 'mail.example.ch',
    target: null,
    matched_by: null,
    values: { name: 'mail.example.ch', serial: '01' },
    changes: {},
    relations: [],
    redacted_fields: [],
    context: {},
    first_run_id: 'run-1',
    last_run_id: 'run-1',
    created_at: '2026-12-05T10:00:05Z',
    updated_at: '2026-12-05T10:00:05Z',
    decided_by: null,
    decided_at: null,
    decision_comment: null,
    result_asset_id: null,
    ...overrides,
  };
}

/** RFC 9457 error response as the HttpClient rejects with it. */
export function problem(status: number, extra: Record<string, unknown> = {}): HttpErrorResponse {
  return new HttpErrorResponse({
    status,
    error: { type: `https://assetra.dev/problems/${status === 409 ? 'conflict' : 'validation'}`, title: `Error ${status}`, status, ...extra },
  });
}
