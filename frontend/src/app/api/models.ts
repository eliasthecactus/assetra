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
  source: string;
  observed_at: string;
  locked: boolean;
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
  sources: Record<string, AttributeSource>;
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
