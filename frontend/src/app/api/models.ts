/**
 * Domain types of the Assetra REST API (docs/api-contract.md).
 *
 * Written by hand against the contract and checked against the backend's OpenAPI document
 * (`frontend/openapi.json`, refreshed by `npm run api:generate`; CI fails when it is stale).
 */

export interface Ref {
  id: string;
  name: string;
}

export type PrincipalKind = 'user' | 'group' | 'service';

export interface PrincipalRef {
  id: string;
  display_name: string;
  email: string | null;
  kind: PrincipalKind;
}

export interface TagRef {
  id: string;
  name: string;
  colour: string;
}

export type Criticality = 'low' | 'medium' | 'high' | 'very_high';
export const CRITICALITIES: Criticality[] = ['low', 'medium', 'high', 'very_high'];

export interface AttributeSource {
  /** `ui`, `api`, `import`, `cli`, `config` or `connector:<instance id>`. */
  source: string;
  /** Last time this source wrote the value. */
  observed_at: string;
  /** Connectors never write a locked field. */
  locked: boolean;
}

/** Provenance of one asset field (`Asset.sources`); the extra keys are present since 1.2 (null when not applicable). */
export interface FieldProvenance extends AttributeSource {
  /** Resolved when `source` is `connector:<id>` and the instance still exists. */
  connector?: { id: string; name: string; kind: string } | null;
  /** Connector run that wrote the value. */
  run_id?: string | null;
  locked_by?: PrincipalRef | null;
  locked_at?: string | null;
  lock_reason?: string | null;
}

export interface Asset {
  id: string;
  type_key: string;
  type_name: string;
  name: string;
  status: string;
  owner: PrincipalRef | null;
  org_unit: Ref | null;
  location: Ref | null;
  criticality: Criticality | null;
  attributes: Record<string, unknown>;
  redacted_fields: string[];
  sources: Record<string, FieldProvenance>;
  /** Since 1.2: linked to connectors and no connector reports it any more. */
  stale: boolean;
  tags: TagRef[];
  created_at: string;
  updated_at: string;
  created_by: string | null;
  updated_by: string | null;
  version: number;
  deleted_at: string | null;
}

export interface AssetCreate {
  type_key: string;
  name: string;
  status?: string;
  owner_id?: string | null;
  org_unit_id?: string | null;
  location_id?: string | null;
  criticality?: string | null;
  attributes?: Record<string, unknown>;
  tags?: string[];
  reason?: string;
}

export interface AssetPatch {
  name?: string;
  status?: string;
  owner_id?: string | null;
  org_unit_id?: string | null;
  location_id?: string | null;
  criticality?: string | null;
  attributes?: Record<string, unknown>;
  tags?: string[];
  reason?: string;
}

export type FieldType =
  | 'string'
  | 'text'
  | 'int'
  | 'decimal'
  | 'bool'
  | 'date'
  | 'datetime'
  | 'enum'
  | 'multi_enum'
  | 'ip'
  | 'cidr'
  | 'mac'
  | 'fqdn'
  | 'url'
  | 'email'
  | 'semver'
  | 'money'
  | 'asset_ref'
  | 'principal_ref'
  | 'secret_ref';

export const FIELD_TYPES: FieldType[] = [
  'string',
  'text',
  'int',
  'decimal',
  'bool',
  'date',
  'datetime',
  'enum',
  'multi_enum',
  'ip',
  'cidr',
  'mac',
  'fqdn',
  'url',
  'email',
  'semver',
  'money',
  'asset_ref',
  'principal_ref',
  'secret_ref',
];

export type Sensitivity = 'public' | 'internal' | 'confidential';

export interface FieldDef {
  type: FieldType;
  label?: string | null;
  help?: string | null;
  required?: boolean;
  unique?: boolean;
  default?: unknown;
  regex?: string | null;
  values?: string[] | null;
  ref_type?: string | null;
  many?: boolean;
  min?: number | null;
  max?: number | null;
  sensitivity?: Sensitivity;
  ai_excluded?: boolean;
  source_of_truth?: string | null;
  notify_before_days?: number | null;
  group?: string | null;
}

export interface EffectiveField extends FieldDef {
  name: string;
  inherited_from: string;
  custom: boolean;
}

export interface Money {
  amount: number;
  currency: string;
}

export interface AssetType {
  key: string;
  name: string;
  description: string;
  icon: string;
  parent_key: string | null;
  module: string | null;
  is_abstract: boolean;
  version: number;
  fields: Record<string, FieldDef>;
  custom_fields: Record<string, FieldDef>;
  effective_fields: EffectiveField[];
  statuses: string[];
  lineage: string[];
  subtypes: string[];
  editable: boolean;
  enabled: boolean;
  asset_count: number;
}

export interface AssetTypeCreate {
  key: string;
  name: string;
  description?: string;
  icon?: string;
  parent_key?: string | null;
  is_abstract?: boolean;
  fields: Record<string, FieldDef>;
  statuses?: string[] | null;
}

export interface AssetTypePatch {
  name?: string;
  description?: string;
  icon?: string;
  is_abstract?: boolean;
  fields?: Record<string, FieldDef>;
  statuses?: string[] | null;
  custom_fields?: Record<string, FieldDef>;
}

export type Cardinality = 'one_to_one' | 'one_to_many' | 'many_to_one' | 'many_to_many';
export const CARDINALITIES: Cardinality[] = ['one_to_one', 'one_to_many', 'many_to_one', 'many_to_many'];

export interface RelationType {
  key: string;
  name: string;
  inverse_name: string;
  from_types: string[];
  to_types: string[];
  cardinality: Cardinality;
  propagates_protection: boolean;
  module: string | null;
  editable: boolean;
}

export interface RelationTypeWrite {
  key?: string;
  name?: string;
  inverse_name?: string;
  from_types?: string[];
  to_types?: string[];
  cardinality?: Cardinality;
  propagates_protection?: boolean;
}

export interface RelationView {
  id: string;
  type_key: string;
  label: string;
  direction: 'out' | 'in';
  other: { id: string; name: string; type_key: string; status: string };
  attributes: Record<string, unknown>;
  valid_from: string | null;
  valid_to: string | null;
  created_at: string;
  /** Since 1.2: `connector` = created by a connector (it may remove it again). */
  origin?: 'manual' | 'connector';
  /** Since 1.2: connector instances currently reporting this relation. */
  reported_by?: Ref[];
}

export interface RelationCreate {
  type_key: string;
  target_id: string;
  direction?: 'out' | 'in';
  attributes?: Record<string, unknown>;
  valid_from?: string | null;
  valid_to?: string | null;
  reason?: string;
}

export interface ImpactNode {
  id: string;
  name: string;
  type_key: string;
  status: string;
  criticality: Criticality | null;
  side: 'root' | 'dependency' | 'dependent';
  depth: number;
}

export interface ImpactEdge {
  id: string;
  type_key: string;
  from_id: string;
  to_id: string;
  label: string;
}

export interface Impact {
  nodes: ImpactNode[];
  edges: ImpactEdge[];
}

export interface ChangeEvent {
  id: number;
  entity_type: string;
  entity_id: string | null;
  asset_id: string | null;
  actor_id: string | null;
  actor_name: string;
  source: string;
  action: string;
  severity: 'info' | 'high';
  diff: Record<string, unknown>;
  reason: string | null;
  at: string;
  /** Since 1.2; null for events without context and all older events. */
  context?: ChangeContext | null;
}

/** Where a change came from (all keys optional). */
export interface ChangeContext {
  connector_id?: string;
  connector_name?: string;
  connector_kind?: string;
  /** Connector run. */
  run_id?: string;
  /** Accepted review queue proposal. */
  proposal_id?: string;
  /** Job that made the change. */
  job_run_id?: string;
}

export interface UiMenuEntry {
  label: string;
  route: string;
  icon: string;
  permission?: string | null;
}

export interface UiAssetTab {
  id: string;
  label: string;
  permission?: string | null;
}

export interface ModuleInfo {
  id: string;
  name: string;
  version: string;
  description: string;
  depends_on: string[];
  default_enabled: boolean;
  enabled: boolean;
  ui: { menu?: UiMenuEntry[] | null; asset_tabs?: UiAssetTab[] | null };
}

export interface ModuleAdmin extends ModuleInfo {
  dependants: string[];
  missing: string[];
}

export interface Scope {
  types: string[];
  org_units: string[];
  locations: string[];
  tags: string[];
}

export interface RoleAssignment {
  id: string;
  role_key: string;
  role_name: string;
  scope: Scope | null;
  source: string;
}

export interface Me {
  id: string;
  kind: 'user' | 'service';
  display_name: string;
  email: string | null;
  username: string | null;
  auth_source: string;
  permissions: string[];
  roles: RoleAssignment[];
  is_break_glass: boolean;
  totp_enabled: boolean;
  reauth_valid_until: string | null;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
  total: number;
}

export interface Items<T> {
  items: T[];
}

export interface Token {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  expires_at: string | null;
  last_used_at: string | null;
  created_at: string;
  revoked_at: string | null;
}

export interface TokenCreated extends Token {
  token: string;
}

export interface TokenCreate {
  name: string;
  scopes: string[];
  expires_in_days: number;
}

export interface Permission {
  key: string;
  description: string;
  module: string;
}

export interface SetupStatus {
  required: boolean;
  stage: 'admin' | 'totp' | 'configure' | 'done';
}

export interface TotpEnrolment {
  otpauth_uri: string;
  secret: string;
}

export interface SetupConfig {
  base_url: string;
  modules: ModuleInfo[];
}

export type LocalLoginPolicy = 'all' | 'break_glass_only';

export interface AuthSourcePublic {
  id: string;
  name: string;
  kind: string;
  preset: string | null;
}

export interface AuthSourcesPublic {
  local_login: LocalLoginPolicy;
  sources: AuthSourcePublic[];
}

export interface SearchHit {
  id: string;
  name: string;
  type_key: string;
  type_name: string;
  status: string;
  snippet: string | null;
}

export interface SavedViewQuery {
  type?: string | null;
  status?: string | null;
  owner?: string | null;
  org_unit?: string | null;
  location?: string | null;
  tag?: string | null;
  criticality?: string | null;
  filter?: string | null;
  q?: string | null;
  columns?: string[] | null;
  sort?: string | null;
  include_deleted?: boolean | null;
  /** `attr.<field>` equality filters. */
  attrs?: Record<string, string> | null;
  /** Since 1.2: `true` / `false` (UI key, the server keeps unknown query keys). */
  stale?: string | null;
  /** Since 1.2: connector instance id. */
  connector?: string | null;
}

export interface SavedView {
  id: string;
  owner_id: string;
  name: string;
  query: SavedViewQuery;
  shared: boolean;
  created_at: string;
  updated_at: string;
}

export interface OrgUnit {
  id: string;
  name: string;
  kind: string;
  parent_id: string | null;
}

export interface TagInfo extends TagRef {
  scope: string | null;
  usage: number;
}

export type BulkOperation =
  | { op: 'create'; data: AssetCreate }
  | { op: 'update'; id: string; version: number; data: AssetPatch }
  | { op: 'delete'; id: string };

export interface BulkResult {
  results: { index: number; op: string; id: string; version: number | null }[];
}

export type ImportAction = 'create' | 'update' | 'unchanged' | 'error';

export interface ImportResult {
  dry_run: boolean;
  total: number;
  created: number;
  updated: number;
  unchanged: number;
  failed: number;
  errors: { row: number; field: string | null; message: string }[];
  preview: {
    row: number;
    action: ImportAction;
    id: string | null;
    name: string;
    changes: Record<string, { old: unknown; new: unknown }>;
  }[];
}

export interface AdminSettings {
  base_url: string;
  local_login: LocalLoginPolicy;
  session_idle_minutes: number;
  session_absolute_hours: number;
}

/** Objects defined in `assetra.yaml` (config as code), by kind. */
export interface ConfigManaged {
  /** `AdminSettings` field names (`base_url`). */
  settings: string[];
  /** Module ids. */
  modules: string[];
  /** Auth source ids. */
  auth_sources: string[];
  /** Role keys. */
  roles: string[];
  /** Org unit paths: ancestor names and the name joined with "/" (`IT/Infrastructure`), case-insensitive. */
  org_units: string[];
  /** Tag names (case-insensitive). */
  tags: string[];
  /** Asset type keys. */
  types: string[];
  /** Relation type keys. */
  relation_types: string[];
  /** Connector instance ids (since 1.2; absent on older backends). */
  connectors?: string[];
}

export type ConfigManagedKind = keyof ConfigManaged;

/** `GET /admin/config-status`: whether `assetra.yaml` is in use and what it defines. */
export interface ConfigStatus {
  enabled: boolean;
  path: string | null;
  sha256: string | null;
  applied_at: string | null;
  /** Why the file could not be applied at the last start (null when it was applied). */
  error: string | null;
  managed: ConfigManaged;
}

export type OidcPreset = 'entra' | 'authentik' | 'keycloak' | 'generic';

export interface RoleMappingRule {
  claim: string;
  value: string;
  role_key: string;
  scope: Scope | null;
}

export interface AuthSourceAdmin {
  id: string;
  kind: 'oidc';
  name: string;
  preset: OidcPreset;
  enabled: boolean;
  issuer: string;
  client_id: string;
  has_client_secret: boolean;
  scopes: string[];
  groups_claim: string;
  role_mapping: RoleMappingRule[];
  jit_provisioning: boolean;
  redirect_uri: string;
}

export interface AuthSourceWrite {
  id?: string;
  kind?: 'oidc';
  name?: string;
  preset?: OidcPreset;
  enabled?: boolean;
  issuer?: string;
  client_id?: string;
  client_secret?: string;
  scopes?: string[];
  groups_claim?: string;
  role_mapping?: RoleMappingRule[];
  jit_provisioning?: boolean;
}

export interface AuthSourceTest {
  ok: boolean;
  issuer?: string | null;
  error?: string | null;
}

export interface Role {
  key: string;
  name: string;
  description: string;
  permissions: string[];
  builtin: boolean;
}

export interface UserAdmin extends PrincipalRef {
  username: string | null;
  idp: string | null;
  is_active: boolean;
  is_break_glass: boolean;
  totp_enabled: boolean;
  last_login_at: string | null;
  created_at: string;
  roles: RoleAssignment[];
}

export interface AuditVerify {
  ok: boolean;
  checked: number;
  first_bad_id: number | null;
  problem: string | null;
  /** Newest event that verified (on failure: the one before the bad event). Compare with an external copy. */
  last_id?: number | null;
  last_hash?: string | null;
  last_at?: string | null;
}

export interface CIA {
  confidentiality: number | null;
  integrity: number | null;
  availability: number | null;
}

export interface ProtectionSource extends CIA {
  asset_id: string;
  name: string;
}

export interface Protection {
  asset_id: string;
  is_primary: boolean;
  manual: CIA | null;
  inherited: CIA & { sources: ProtectionSource[] };
  effective: CIA;
  override: boolean;
  justification: string | null;
  updated_at: string | null;
  updated_by: string | null;
  /** The asset's pending four-eyes change request, if any. */
  pending_request: IsmsChangeRequest | null;
}

/** Body of `PUT /isms/assets/{id}/protection` (`ProtectionPut`). */
export interface ProtectionWrite extends CIA {
  override: boolean;
  justification?: string | null;
  /** Reason for the change: history reason when applied, request comment when held for approval. */
  comment?: string | null;
}

export type CiaKey = keyof CIA;
export type ChangeRequestStatus = 'pending' | 'approved' | 'rejected' | 'withdrawn';
export const CHANGE_REQUEST_STATUSES: ChangeRequestStatus[] = ['pending', 'approved', 'rejected', 'withdrawn'];

/** A protection change of a crown jewel held back for a second person's approval. */
export interface IsmsChangeRequest {
  id: string;
  asset_id: string;
  asset_name: string;
  asset_type_key: string;
  status: ChangeRequestStatus;
  requested: CIA & { override: boolean; justification: string | null };
  before: CIA;
  after: CIA;
  lowered: CiaKey[];
  comment: string | null;
  requested_by: string | null;
  requested_by_name: string;
  requested_at: string;
  decided_by: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  decision_comment: string | null;
}

/** Result of a protection PUT: applied directly (200) or held as a change request (202). */
export type ProtectionSaveResult =
  | { kind: 'applied'; protection: Protection }
  | { kind: 'requested'; request: IsmsChangeRequest };

export interface UnclassifiedAsset {
  id: string;
  name: string;
  type_key: string;
}

export interface IsmsScaleLevel {
  value: number;
  key: Criticality;
  label: string;
}

export interface IsmsOverview {
  assets_total: number;
  with_owner: number;
  with_classification: number;
  crown_jewels: { id: string; name: string; type_key: string; effective: CIA }[];
  unclassified_primary: number;
}

export const DEFAULT_STATUSES = ['planned', 'in_stock', 'in_use', 'in_repair', 'retired', 'disposed'];

/* ---------------------------------------------------------------------------------------------
 * Since 1.2: connectors, review queue, jobs and events, asset provenance (docs/api-contract.md)
 * ------------------------------------------------------------------------------------------- */

/** `GET /meta/cron`: validation and next run times (UTC) of a cron expression. */
export interface CronPreview {
  valid: boolean;
  error: string | null;
  next: string[];
}

/** Subset of JSON Schema 2020-12 used by connector config/secrets and job payload schemas. */
export type SchemaType = 'object' | 'array' | 'string' | 'integer' | 'number' | 'boolean';

export type SchemaFormat =
  | 'host'
  | 'fqdn'
  | 'ip'
  | 'cidr'
  | 'uri'
  | 'email'
  | 'cron'
  | 'timezone'
  | 'asset-ref'
  | 'textarea'
  | 'password'
  | 'pem';

export interface SchemaNode {
  type: SchemaType;
  title?: string;
  description?: string;
  default?: unknown;
  examples?: unknown[];
  properties?: Record<string, SchemaNode>;
  required?: string[];
  additionalProperties?: false;
  items?: SchemaNode;
  minItems?: number;
  maxItems?: number;
  uniqueItems?: boolean;
  enum?: string[];
  minLength?: number;
  maxLength?: number;
  pattern?: string;
  /** Unknown formats render as a plain text input. */
  format?: SchemaFormat | string;
  minimum?: number;
  maximum?: number;
  writeOnly?: true;
  'x-assetra-group'?: string;
  'x-assetra-order'?: number;
  'x-assetra-asset-types'?: string[];
  'x-assetra-enum-labels'?: Record<string, string>;
  'x-assetra-advanced'?: true;
}

export interface ConnectorTarget {
  type_key: string;
  type_name: string;
  /** Writable keys: core field keys (name, status, ...) and attribute names. */
  fields: string[];
  /** Written only when the connector creates the asset. */
  create_only: string[];
  /** Default ordered match rules (the external id link is always first). */
  match_rules: string[][];
  /** Relation type keys the kind may create. */
  relations: string[];
}

export interface ConnectorKind {
  key: string;
  name: string;
  description: string;
  module: string;
  version: string;
  /** Owning module enabled. */
  available: boolean;
  config_schema: SchemaNode;
  secrets_schema: SchemaNode | null;
  targets: ConnectorTarget[];
  default_schedule: string | null;
  default_timeout_seconds: number;
  supports_test: boolean;
  supports_partial: boolean;
  outbound_summary: string;
}

export type ConnectorMode = 'apply' | 'propose';
export type ConnectorRunStatus = 'queued' | 'running' | 'succeeded' | 'completed_with_errors' | 'failed' | 'cancelled';
export const CONNECTOR_RUN_STATUSES: ConnectorRunStatus[] = [
  'queued',
  'running',
  'succeeded',
  'completed_with_errors',
  'failed',
  'cancelled',
];

export interface RunCounts {
  seen: number;
  matched: number;
  created: number;
  updated: number;
  unchanged: number;
  proposed: number;
  skipped: number;
  errors: number;
  warnings: number;
  stale: number;
  unstale: number;
  relations_created: number;
  relations_removed: number;
  fields_locked: number;
  fields_conflicting: number;
}

export interface ConnectorRunSummary {
  id: string;
  status: ConnectorRunStatus;
  dry_run: boolean;
  partial: boolean;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  counts: RunCounts;
}

export interface ConnectorOutbound {
  hosts: string[];
  endpoints: string[];
  dns_servers: string[];
  dynamic: string | null;
}

export interface ConnectorInstance {
  id: string;
  kind: string;
  kind_name: string;
  kind_available: boolean;
  module: string;
  name: string;
  description: string;
  enabled: boolean;
  mode: ConnectorMode;
  schedule: string | null;
  timezone: string;
  next_run_at: string | null;
  stale_after_runs: number | null;
  stale_guard_percent: number | null;
  timeout_seconds: number;
  match_rules: Record<string, string[][]> | null;
  effective_match_rules: Record<string, string[][]>;
  config: Record<string, unknown>;
  secrets_set: string[];
  outbound: ConnectorOutbound;
  last_run: ConnectorRunSummary | null;
  last_success_at: string | null;
  active_run: ConnectorRunSummary | null;
  stats: { links: number; stale: number; open_proposals: number };
  created_at: string;
  created_by: PrincipalRef | null;
  updated_at: string;
  updated_by: PrincipalRef | null;
  version: number;
}

export interface ConnectorCreate {
  id: string;
  kind: string;
  name: string;
  description?: string;
  enabled?: boolean;
  mode?: ConnectorMode;
  schedule?: string | null;
  timezone?: string;
  stale_after_runs?: number | null;
  stale_guard_percent?: number | null;
  timeout_seconds?: number;
  match_rules?: Record<string, string[][]> | null;
  config: Record<string, unknown>;
  secrets?: Record<string, string>;
}

export interface ConnectorPatch {
  name?: string;
  description?: string;
  enabled?: boolean;
  mode?: ConnectorMode;
  schedule?: string | null;
  timezone?: string;
  stale_after_runs?: number | null;
  stale_guard_percent?: number | null;
  timeout_seconds?: number;
  match_rules?: Record<string, string[][]> | null;
  /** Replaces the whole config: send the complete object. */
  config?: Record<string, unknown>;
  /** Per secret: string = set or replace, null = clear, omitted = keep. */
  secrets?: Record<string, string | null>;
}

export interface RunRequest {
  dry_run?: boolean;
  scope?: { asset_ids: string[] } | null;
}

export interface TestResult {
  ok: boolean;
  message: string;
  duration_ms: number;
  details: { label: string; value: string }[];
}

export type StalePhase = 'applied' | 'skipped_partial' | 'skipped_failed' | 'skipped_guard' | 'disabled';

export interface ConnectorRun {
  id: string;
  connector_id: string;
  connector_name: string;
  kind: string;
  status: ConnectorRunStatus;
  dry_run: boolean;
  partial: boolean;
  scope: { asset_ids: string[] } | null;
  trigger: 'schedule' | 'manual' | 'event' | 'cli';
  triggered_by: PrincipalRef | null;
  job_run_id: string | null;
  queued_at: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  counts: RunCounts;
  stale_phase: StalePhase | null;
  failed_scopes: { key: string; message: string }[];
  error: string | null;
  items_total: number;
  items_truncated: boolean;
  log_total: number;
  log_truncated: boolean;
}

export type RunItemAction =
  | 'create'
  | 'update'
  | 'link'
  | 'propose_create'
  | 'propose_link'
  | 'skip'
  | 'error'
  | 'stale'
  | 'unstale'
  | 'relation_create'
  | 'relation_remove'
  | 'proposal_obsolete';
export const RUN_ITEM_ACTIONS: RunItemAction[] = [
  'create',
  'update',
  'link',
  'propose_create',
  'propose_link',
  'skip',
  'error',
  'stale',
  'unstale',
  'relation_create',
  'relation_remove',
  'proposal_obsolete',
];

export type ValueChanges = Record<string, { old: unknown; new: unknown; redacted?: true }>;

export interface RunItem {
  seq: number;
  action: RunItemAction;
  type_key: string;
  external_id: string | null;
  asset: Ref | null;
  name: string;
  changes: ValueChanges;
  relation: { type_key: string; from: { id: string | null; name: string }; to: { id: string | null; name: string } } | null;
  message: string | null;
}

export type LogLevel = 'debug' | 'info' | 'warning' | 'error';

export interface RunLogLine {
  seq: number;
  at: string;
  level: LogLevel;
  message: string;
  external_id: string | null;
}

export interface AssetConnectorLink {
  connector: { id: string; name: string; kind: string; enabled: boolean; kind_available: boolean };
  type_key: string;
  external_id: string;
  first_seen_at: string;
  last_seen_at: string;
  last_seen_run_id: string | null;
  missed_runs: number;
  stale: boolean;
  stale_since: string | null;
  scope_keys: string[];
  context: Record<string, unknown>;
  supports_refresh: boolean;
}

export interface ConnectorLink extends AssetConnectorLink {
  asset: { id: string; name: string; type_key: string; status: string; deleted: boolean };
}

/** `GET /assets/{id}/sources`. */
export interface AssetSources {
  stale: boolean;
  links: AssetConnectorLink[];
  fields: Record<string, FieldProvenance>;
}

/** `POST /assets/{id}/locks`. */
export interface LockChange {
  lock?: string[];
  unlock?: string[];
  reason?: string | null;
}

export type ProposalKind = 'create' | 'link';
export type ProposalStatus = 'open' | 'accepted' | 'rejected' | 'obsolete';

export interface ConnectorProposal {
  id: string;
  connector: { id: string; name: string; kind: string };
  kind: ProposalKind;
  status: ProposalStatus;
  type_key: string;
  type_name: string;
  external_id: string;
  name: string;
  target: { id: string; name: string; type_key: string; status: string } | null;
  matched_by: string[] | null;
  values: Record<string, unknown>;
  changes: ValueChanges;
  relations: {
    type_key: string;
    direction: 'out' | 'in';
    other: { id: string | null; name: string; type_key: string };
    resolvable: boolean;
  }[];
  redacted_fields: string[];
  context: Record<string, unknown>;
  first_run_id: string;
  last_run_id: string;
  created_at: string;
  updated_at: string;
  decided_by: PrincipalRef | null;
  decided_at: string | null;
  decision_comment: string | null;
  result_asset_id: string | null;
}

export interface ProposalAccept {
  overrides?: {
    name?: string;
    status?: string;
    owner_id?: string | null;
    org_unit_id?: string | null;
    location_id?: string | null;
    criticality?: string | null;
    attributes?: Record<string, unknown>;
    tags?: string[];
  };
  reason?: string | null;
}

export interface ProposalResult {
  id: string;
  ok: boolean;
  status: number;
  error: string | null;
  asset_id: string | null;
}

export type JobRunStatus = 'queued' | 'running' | 'succeeded' | 'failed' | 'retried' | 'cancelled';
export const JOB_RUN_STATUSES: JobRunStatus[] = ['queued', 'running', 'succeeded', 'failed', 'retried', 'cancelled'];
export type JobTrigger = 'schedule' | 'manual' | 'retry' | 'event' | 'cli' | 'system';
export const JOB_TRIGGERS: JobTrigger[] = ['schedule', 'manual', 'retry', 'event', 'cli', 'system'];

export interface JobRun {
  id: string;
  job_id: string;
  schedule_key: string | null;
  status: JobRunStatus;
  trigger: JobTrigger;
  triggered_by: PrincipalRef | null;
  attempt: number;
  max_attempts: number;
  retry_of: string | null;
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: string | null;
  run_after: string;
  started_at: string | null;
  finished_at: string | null;
  duration_ms: number | null;
  worker_id: string | null;
  cancel_requested: boolean;
  created_at: string;
  links: { connector_run_id?: string };
}

export type JobRunSummary = Pick<JobRun, 'id' | 'status' | 'trigger' | 'attempt' | 'started_at' | 'finished_at' | 'duration_ms' | 'error'>;

export interface JobSchedule {
  /** `job:<job id>` or `connector:<instance id>`. */
  key: string;
  job_id: string;
  owner: { kind: 'job' | 'connector'; id: string; name: string };
  cron: string;
  default_cron: string | null;
  timezone: string;
  enabled: boolean;
  /** False for connector schedules. */
  editable: boolean;
  next_run_at: string | null;
  last_enqueued_at: string | null;
  last_skipped_at: string | null;
  last_run: JobRunSummary | null;
}

export interface JobDefinition {
  id: string;
  module: string;
  description: string;
  enabled: boolean;
  manual: boolean;
  payload_schema: SchemaNode | null;
  timeout_seconds: number;
  max_attempts: number;
  default_cron: string | null;
  schedule: JobSchedule | null;
  last_run: JobRunSummary | null;
  active_run: JobRunSummary | null;
}

export interface RunnerWorker {
  id: string;
  hostname: string;
  pid: number;
  version: string;
  in_process: boolean;
  started_at: string;
  last_seen_at: string;
  concurrency: number;
  running: number;
  alive: boolean;
}

export interface RunnerStatus {
  in_process: boolean;
  workers: RunnerWorker[];
  queue: { queued: number; due: number; running: number; failed_24h: number; oldest_due_at: string | null };
  outbox: { pending: number; retrying: number; dead: number; oldest_pending_at: string | null };
}

export type EventDeliveryStatus = 'pending' | 'delivered' | 'dead';

export interface EventDelivery {
  id: number;
  event_id: number;
  event_name: string;
  event_at: string;
  payload: Record<string, unknown>;
  subscriber: string;
  status: EventDeliveryStatus;
  attempts: number;
  next_attempt_at: string | null;
  last_error: string | null;
  delivered_at: string | null;
}

export interface EventSubscriber {
  id: string;
  module: string;
  pattern: string;
  enabled: boolean;
}
