import { inject, Injectable } from '@angular/core';
import { ApiHttp, CallOptions, ifMatch } from './http';
import {
  Asset,
  ConnectorCreate,
  ConnectorInstance,
  ConnectorKind,
  ConnectorLink,
  ConnectorPatch,
  ConnectorProposal,
  ConnectorRun,
  ConnectorRunStatus,
  Items,
  LogLevel,
  Page,
  ProposalAccept,
  ProposalKind,
  ProposalResult,
  ProposalStatus,
  RunItem,
  RunItemAction,
  RunLogLine,
  RunRequest,
  TestResult,
} from './models';

const enc = encodeURIComponent;

export interface RunQuery {
  status?: ConnectorRunStatus | null;
  dry_run?: boolean | null;
  limit?: number;
  cursor?: string | null;
}

export interface LinkQuery {
  type?: string | null;
  stale?: boolean | null;
  q?: string | null;
  limit?: number;
  cursor?: string | null;
}

export interface RunItemQuery {
  action?: RunItemAction[] | null;
  type?: string | null;
  limit?: number;
  cursor?: string | null;
}

export interface RunLogQuery {
  /** Minimum level (server default `info`). */
  level?: LogLevel | null;
  limit?: number;
  cursor?: string | null;
}

export interface ProposalQuery {
  /** Default `open`; `all` for every status. */
  status?: ProposalStatus | 'all' | null;
  connector_id?: string | null;
  type?: string | null;
  kind?: ProposalKind | null;
  q?: string | null;
  limit?: number;
  cursor?: string | null;
}

/** Connector kinds and instances, runs, links (since 1.2). */
@Injectable({ providedIn: 'root' })
export class ConnectorsApi {
  private readonly http = inject(ApiHttp);

  kinds(includeUnavailable = false, opts?: CallOptions): Promise<Items<ConnectorKind>> {
    return this.http.get('/connector-kinds', { include_unavailable: includeUnavailable || null }, opts);
  }

  kind(key: string, opts?: CallOptions): Promise<ConnectorKind> {
    return this.http.get(`/connector-kinds/${enc(key)}`, undefined, opts);
  }

  /** Tests unsaved values of the create form. */
  testKind(key: string, body: { config: Record<string, unknown>; secrets?: Record<string, string> }, opts?: CallOptions): Promise<TestResult> {
    return this.http.post(`/connector-kinds/${enc(key)}/test`, body, opts);
  }

  list(q: { kind?: string | null; enabled?: boolean | null } = {}, opts?: CallOptions): Promise<Items<ConnectorInstance>> {
    return this.http.get('/connectors', { ...q }, opts);
  }

  get(id: string, opts?: CallOptions): Promise<ConnectorInstance> {
    return this.http.get(`/connectors/${enc(id)}`, undefined, opts);
  }

  /** Needs a recent re-authentication (handled by the interceptor). */
  create(body: ConnectorCreate, opts?: CallOptions): Promise<ConnectorInstance> {
    return this.http.post('/connectors', body, opts);
  }

  /** Re-authentication when the body contains `config`, `secrets` or `match_rules`. */
  update(id: string, version: number, body: ConnectorPatch, opts?: CallOptions): Promise<ConnectorInstance> {
    return this.http.patch(`/connectors/${enc(id)}`, body, { ...opts, headers: { ...opts?.headers, ...ifMatch(version) } });
  }

  delete(id: string, opts?: CallOptions): Promise<unknown> {
    return this.http.delete(`/connectors/${enc(id)}`, undefined, opts);
  }

  /** Tests the stored instance with optional unsaved edits merged over the stored values. */
  test(id: string, body: { config?: Record<string, unknown>; secrets?: Record<string, string | null> } = {}, opts?: CallOptions): Promise<TestResult> {
    return this.http.post(`/connectors/${enc(id)}/test`, body, opts);
  }

  run(id: string, body: RunRequest = {}, opts?: CallOptions): Promise<ConnectorRun> {
    return this.http.post(`/connectors/${enc(id)}/run`, body, opts);
  }

  runs(id: string, q: RunQuery = {}, opts?: CallOptions): Promise<Page<ConnectorRun>> {
    return this.http.get(`/connectors/${enc(id)}/runs`, { ...q }, opts);
  }

  links(id: string, q: LinkQuery = {}, opts?: CallOptions): Promise<Page<ConnectorLink>> {
    return this.http.get(`/connectors/${enc(id)}/links`, { ...q }, opts);
  }

  getRun(runId: string, opts?: CallOptions): Promise<ConnectorRun> {
    return this.http.get(`/connector-runs/${enc(runId)}`, undefined, opts);
  }

  runItems(runId: string, q: RunItemQuery = {}, opts?: CallOptions): Promise<Page<RunItem>> {
    return this.http.get(`/connector-runs/${enc(runId)}/items`, { ...q }, opts);
  }

  runLog(runId: string, q: RunLogQuery = {}, opts?: CallOptions): Promise<Page<RunLogLine>> {
    return this.http.get(`/connector-runs/${enc(runId)}/log`, { ...q }, opts);
  }

  cancelRun(runId: string, opts?: CallOptions): Promise<ConnectorRun> {
    return this.http.post(`/connector-runs/${enc(runId)}/cancel`, {}, opts);
  }
}

/** Review queue of connector proposals (since 1.2). */
@Injectable({ providedIn: 'root' })
export class ProposalsApi {
  private readonly http = inject(ApiHttp);

  list(q: ProposalQuery = {}, opts?: CallOptions): Promise<Page<ConnectorProposal>> {
    return this.http.get('/connector-proposals', { ...q }, opts);
  }

  get(id: string, opts?: CallOptions): Promise<ConnectorProposal> {
    return this.http.get(`/connector-proposals/${enc(id)}`, undefined, opts);
  }

  accept(id: string, body: ProposalAccept = {}, opts?: CallOptions): Promise<{ proposal: ConnectorProposal; asset: Asset }> {
    return this.http.post(`/connector-proposals/${enc(id)}/accept`, body, opts);
  }

  reject(id: string, comment?: string | null, opts?: CallOptions): Promise<ConnectorProposal> {
    return this.http.post(`/connector-proposals/${enc(id)}/reject`, comment ? { comment } : {}, opts);
  }

  acceptMany(ids: string[], reason?: string | null, opts?: CallOptions): Promise<{ results: ProposalResult[] }> {
    return this.http.post('/connector-proposals:accept', reason ? { ids, reason } : { ids }, opts);
  }

  rejectMany(ids: string[], comment?: string | null, opts?: CallOptions): Promise<{ results: ProposalResult[] }> {
    return this.http.post('/connector-proposals:reject', comment ? { ids, comment } : { ids }, opts);
  }
}
