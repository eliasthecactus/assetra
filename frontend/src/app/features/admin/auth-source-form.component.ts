import { Component, computed, effect, inject, input, OnInit, output, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { AdminApi } from '../../api/admin.api';
import {
  AuthSourceAdmin,
  AuthSourceTest,
  AuthSourceWrite,
  OidcPreset,
  Role,
  RoleMappingRule,
  Scope,
} from '../../api/models';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { fieldErrors, problemMessage, problemOf } from '../../core/problem';
import { CopyButtonComponent } from '../../ui/copy/copy-button.component';
import { isAuthSourceId, isTenantGuid, suggestAuthSourceId } from './identifiers';
import { normalizeScope } from './scope';
import { ScopeEditorComponent } from './scope-editor.component';

export const OIDC_PRESETS: OidcPreset[] = ['entra', 'authentik', 'keycloak', 'generic'];

/** Issuer templates per preset; `<...>` parts are filled in by the administrator. */
export const PRESET_ISSUERS: Record<OidcPreset, string> = {
  entra: 'https://login.microsoftonline.com/<tenant>/v2.0',
  authentik: 'https://<authentik-host>/application/o/<application-slug>/',
  keycloak: 'https://<keycloak-host>/realms/<realm>',
  generic: 'https://<issuer>',
};

const DEFAULT_SCOPES = ['openid', 'profile', 'email'];

interface MappingDraft {
  claim: string;
  value: string;
  role_key: string;
  restrict: boolean;
  scope: Scope | null;
}

interface Draft {
  id: string;
  name: string;
  preset: OidcPreset;
  enabled: boolean;
  tenant: string;
  issuer: string;
  client_id: string;
  client_secret: string;
  scopes: string;
  groups_claim: string;
  jit_provisioning: boolean;
  mappings: MappingDraft[];
}

/** Entra tenant id/domain from an issuer URL (`https://login.microsoftonline.com/<tenant>/v2.0`). */
export function entraTenant(issuer: string): string {
  const m = /^https:\/\/login\.microsoftonline\.com\/([^/]+)\/v2\.0\/?$/.exec(issuer.trim());
  return m && m[1] !== '<tenant>' ? m[1] : '';
}

/**
 * Create/edit form for an OIDC auth source including role mapping. Works standalone (admin page and
 * setup wizard). Emits the saved source.
 */
@Component({
  selector: 'app-auth-source-form',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TranslatePipe,
    CopyButtonComponent,
    ScopeEditorComponent,
  ],
  template: `
    <form class="stack" (ngSubmit)="save()" novalidate data-testid="auth-source-form">
      <fieldset class="group">
        <legend>{{ 'admin.authSources.general' | t }}</legend>
        <div class="form-grid">
          <div class="field">
            <label for="as-preset" class="required">{{ 'admin.authSources.preset' | t }}</label>
            <p-select
              inputId="as-preset"
              name="preset"
              [options]="presetOptions()"
              optionLabel="label"
              optionValue="value"
              [(ngModel)]="draft.preset"
              (ngModelChange)="applyPreset($event)"
              appendTo="body"
              [fluid]="true"
            />
          </div>
          <div class="field">
            <label for="as-name" class="required">{{ 'common.name' | t }}</label>
            <input
              id="as-name"
              name="name"
              pInputText
              [(ngModel)]="draft.name"
              (ngModelChange)="suggestId()"
              required
              maxlength="100"
              [invalid]="!!errors()['name']"
              [attr.aria-describedby]="errors()['name'] ? 'as-name-err' : null"
              [fluid]="true"
            />
            @if (errors()['name']) {
              <span class="error-text" id="as-name-err">{{ errors()['name'] }}</span>
            }
          </div>
          <div class="field">
            <label for="as-id" class="required">{{ 'admin.authSources.id' | t }}</label>
            <input
              id="as-id"
              name="id"
              pInputText
              class="mono"
              [(ngModel)]="draft.id"
              (ngModelChange)="idTouched = true"
              [disabled]="!!source()"
              required
              maxlength="63"
              autocomplete="off"
              spellcheck="false"
              [invalid]="!!errors()['id']"
              aria-describedby="as-id-help"
              [fluid]="true"
            />
            <span class="help" id="as-id-help">{{ errors()['id'] || ('admin.authSources.idHelp' | t) }}</span>
          </div>
          <div class="field field-check">
            <p-checkbox inputId="as-enabled" name="enabled" [binary]="true" [(ngModel)]="draft.enabled" />
            <label for="as-enabled">{{ 'common.enabled' | t }}</label>
          </div>
        </div>
      </fieldset>

      <fieldset class="group">
        <legend>{{ 'admin.authSources.connection' | t }}</legend>
        <div class="form-grid">
          @if (draft.preset === 'entra') {
            <div class="field">
              <label for="as-tenant" class="required">{{ 'admin.authSources.tenant' | t }}</label>
              <input
                id="as-tenant"
                name="tenant"
                pInputText
                class="mono"
                [(ngModel)]="draft.tenant"
                (ngModelChange)="tenantChanged()"
                required
                autocomplete="off"
                spellcheck="false"
                placeholder="00000000-0000-0000-0000-000000000000"
                [invalid]="!!errors()['tenant']"
                aria-describedby="as-tenant-help"
                [fluid]="true"
              />
              <span class="help" [class.error-text]="!!errors()['tenant']" id="as-tenant-help">{{
                errors()['tenant'] || ('admin.authSources.tenantHelp' | t)
              }}</span>
            </div>
          }
          <div class="field wide">
            <label for="as-issuer" class="required">{{ 'admin.authSources.issuer' | t }}</label>
            <input
              id="as-issuer"
              name="issuer"
              type="url"
              pInputText
              class="mono"
              [(ngModel)]="draft.issuer"
              [placeholder]="issuerTemplate()"
              required
              [invalid]="!!errors()['issuer']"
              aria-describedby="as-issuer-help"
              [fluid]="true"
            />
            <span class="help" id="as-issuer-help">{{ errors()['issuer'] || ('admin.authSources.issuerHelp' | t) }}</span>
          </div>
          <div class="field">
            <label for="as-client-id" class="required">{{ 'admin.authSources.clientId' | t }}</label>
            <input
              id="as-client-id"
              name="client_id"
              pInputText
              class="mono"
              [(ngModel)]="draft.client_id"
              required
              [invalid]="!!errors()['client_id']"
              [fluid]="true"
            />
            @if (errors()['client_id']) {
              <span class="error-text">{{ errors()['client_id'] }}</span>
            }
          </div>
          <div class="field">
            <label for="as-secret">{{ 'admin.authSources.clientSecret' | t }}</label>
            <input
              id="as-secret"
              name="client_secret"
              type="password"
              pInputText
              [(ngModel)]="draft.client_secret"
              autocomplete="new-password"
              [placeholder]="source()?.has_client_secret ? ('admin.authSources.secretUnchanged' | t) : ''"
              aria-describedby="as-secret-help"
              [fluid]="true"
            />
            <span class="help" id="as-secret-help">
              {{ (source()?.has_client_secret ? 'admin.authSources.secretStored' : 'admin.authSources.secretHelp') | t }}
            </span>
          </div>
          <div class="field">
            <label for="as-scopes">{{ 'admin.authSources.scopes' | t }}</label>
            <input
              id="as-scopes"
              name="scopes"
              pInputText
              class="mono"
              [(ngModel)]="draft.scopes"
              aria-describedby="as-scopes-help"
              [fluid]="true"
            />
            <span class="help" id="as-scopes-help">{{ 'admin.authSources.scopesHelp' | t }}</span>
          </div>
          <div class="field">
            <label for="as-groups-claim">{{ 'admin.authSources.groupsClaim' | t }}</label>
            <input
              id="as-groups-claim"
              name="groups_claim"
              pInputText
              class="mono"
              [(ngModel)]="draft.groups_claim"
              aria-describedby="as-groups-help"
              [fluid]="true"
            />
            <span class="help" id="as-groups-help">
              {{ (draft.preset === 'entra' ? 'admin.authSources.groupsClaimEntra' : 'admin.authSources.groupsClaimHelp') | t }}
            </span>
          </div>
          <div class="field field-check">
            <p-checkbox inputId="as-jit" name="jit" [binary]="true" [(ngModel)]="draft.jit_provisioning" />
            <label for="as-jit">{{ 'admin.authSources.jit' | t }}</label>
          </div>
          @if (source(); as s) {
            <div class="field wide">
              <span class="label" id="as-redirect-label">{{ 'admin.authSources.redirectUri' | t }}</span>
              <div class="row">
                <code class="mono" aria-labelledby="as-redirect-label">{{ s.redirect_uri }}</code>
                <app-copy-button [value]="s.redirect_uri" [label]="'admin.authSources.copyRedirect' | t" />
              </div>
              <span class="help">{{ 'admin.authSources.redirectHelp' | t }}</span>
            </div>
          } @else {
            <p class="help muted wide">{{ 'admin.authSources.redirectAfterSave' | t }}</p>
          }
        </div>
      </fieldset>

      <fieldset class="group">
        <legend>{{ 'admin.authSources.roleMapping' | t }}</legend>
        <p class="help muted small">{{ 'admin.authSources.roleMappingHelp' | t }}</p>
        <div class="stack">
          @for (m of draft.mappings; track $index; let i = $index) {
            <div class="mapping panel" role="group" [attr.aria-label]="'admin.authSources.rule' | t: { n: i + 1 }">
              <div class="form-grid">
                <div class="field">
                  <label [for]="'as-m-claim-' + i">{{ 'admin.authSources.claim' | t }}</label>
                  <input
                    [id]="'as-m-claim-' + i"
                    [name]="'claim' + i"
                    pInputText
                    class="mono"
                    [(ngModel)]="m.claim"
                    required
                    [fluid]="true"
                  />
                </div>
                <div class="field">
                  <label [for]="'as-m-value-' + i">{{ 'admin.authSources.claimValue' | t }}</label>
                  <input
                    [id]="'as-m-value-' + i"
                    [name]="'value' + i"
                    pInputText
                    class="mono"
                    [(ngModel)]="m.value"
                    required
                    [fluid]="true"
                  />
                </div>
                <div class="field">
                  <label [for]="'as-m-role-' + i">{{ 'admin.authSources.role' | t }}</label>
                  @if (roles().length) {
                    <p-select
                      [inputId]="'as-m-role-' + i"
                      [name]="'role' + i"
                      [options]="roles()"
                      optionLabel="name"
                      optionValue="key"
                      [(ngModel)]="m.role_key"
                      [filter]="roles().length > 8"
                      [placeholder]="'common.select' | t"
                      appendTo="body"
                      [fluid]="true"
                    />
                  } @else {
                    <input
                      [id]="'as-m-role-' + i"
                      [name]="'role' + i"
                      pInputText
                      class="mono"
                      [(ngModel)]="m.role_key"
                      required
                      [fluid]="true"
                    />
                  }
                </div>
                <div class="field field-check">
                  <p-checkbox
                    [inputId]="'as-m-restrict-' + i"
                    [name]="'restrict' + i"
                    [binary]="true"
                    [(ngModel)]="m.restrict"
                  />
                  <label [for]="'as-m-restrict-' + i">{{ 'admin.scope.restrict' | t }}</label>
                </div>
              </div>
              @if (m.restrict) {
                <app-scope-editor [(value)]="m.scope" [idPrefix]="'as-m-scope-' + i" />
              }
              <div class="form-actions">
                <p-button
                  type="button"
                  icon="pi pi-trash"
                  [label]="'admin.authSources.removeRule' | t"
                  severity="danger"
                  [text]="true"
                  size="small"
                  (onClick)="removeMapping(i)"
                />
              </div>
            </div>
          } @empty {
            <p class="muted small">{{ 'admin.authSources.noRules' | t }}</p>
          }
          <div>
            <p-button
              type="button"
              icon="pi pi-plus"
              [label]="'admin.authSources.addRule' | t"
              [text]="true"
              size="small"
              (onClick)="addMapping()"
            />
          </div>
        </div>
      </fieldset>

      @if (generalError()) {
        <p-message severity="error" [text]="generalError()!" />
      }
      @if (testResult(); as r) {
        <p-message
          [severity]="r.ok ? 'success' : 'error'"
          [text]="r.ok ? ('admin.authSources.testOk' | t: { issuer: r.issuer ?? '' }) : ('admin.authSources.testFailed' | t: { error: r.error ?? '' })"
        />
      }
      <div class="form-actions">
        @if (source()) {
          <p-button
            type="button"
            icon="pi pi-bolt"
            [label]="'admin.authSources.test' | t"
            severity="secondary"
            [outlined]="true"
            [loading]="testing()"
            (onClick)="test()"
          />
        }
        <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="cancelled.emit()" />
        <p-button type="submit" [label]="'common.save' | t" icon="pi pi-check" [loading]="busy()" data-testid="auth-source-save" />
      </div>
    </form>
  `,
  styles: `
    .mapping {
      display: flex;
      flex-direction: column;
      gap: 0.5rem;
      padding: 0.75rem;
    }
    .wide {
      grid-column: 1 / -1;
    }
  `,
})
export class AuthSourceFormComponent implements OnInit {
  private readonly admin = inject(AdminApi);
  private readonly i18n = inject(I18n);
  private readonly toast = inject(MessageService);

  readonly source = input<AuthSourceAdmin | null>(null);
  readonly saved = output<AuthSourceAdmin>();
  readonly cancelled = output<void>();

  protected draft: Draft = this.emptyDraft();
  protected idTouched = false;
  protected readonly roles = signal<Role[]>([]);
  protected readonly busy = signal(false);
  protected readonly testing = signal(false);
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly generalError = signal<string | null>(null);
  protected readonly testResult = signal<AuthSourceTest | null>(null);

  protected readonly presetOptions = computed(() => {
    this.i18n.lang();
    return OIDC_PRESETS.map((p) => ({ value: p, label: this.i18n.t(`admin.authSources.presets.${p}`) }));
  });

  constructor() {
    effect(() => {
      const s = this.source();
      untracked(() => {
        this.draft = s ? this.fromSource(s) : this.emptyDraft();
        this.idTouched = !!s;
        this.errors.set({});
        this.generalError.set(null);
        this.testResult.set(null);
      });
    });
  }

  ngOnInit(): void {
    this.admin
      .roles({ silent: true })
      .then((r) => this.roles.set(r.items))
      .catch(() => this.roles.set([]));
  }

  protected issuerTemplate(): string {
    return PRESET_ISSUERS[this.draft.preset];
  }

  private emptyDraft(): Draft {
    return {
      id: '',
      name: '',
      preset: 'generic',
      enabled: true,
      tenant: '',
      issuer: '',
      client_id: '',
      client_secret: '',
      scopes: DEFAULT_SCOPES.join(' '),
      groups_claim: 'groups',
      jit_provisioning: true,
      mappings: [],
    };
  }

  private fromSource(s: AuthSourceAdmin): Draft {
    return {
      id: s.id,
      name: s.name,
      preset: s.preset,
      enabled: s.enabled,
      tenant: s.preset === 'entra' ? entraTenant(s.issuer) : '',
      issuer: s.issuer,
      client_id: s.client_id,
      client_secret: '',
      scopes: s.scopes.join(' '),
      groups_claim: s.groups_claim,
      jit_provisioning: s.jit_provisioning,
      mappings: s.role_mapping.map((m) => ({
        claim: m.claim,
        value: m.value,
        role_key: m.role_key,
        restrict: !!normalizeScope(m.scope),
        scope: normalizeScope(m.scope),
      })),
    };
  }

  protected applyPreset(preset: OidcPreset): void {
    this.draft.scopes = DEFAULT_SCOPES.join(' ');
    this.draft.groups_claim = 'groups';
    if (preset === 'entra') {
      this.draft.issuer = this.draft.tenant ? PRESET_ISSUERS.entra.replace('<tenant>', this.draft.tenant) : '';
    } else if (this.draft.issuer.startsWith('https://login.microsoftonline.com/')) {
      this.draft.issuer = '';
    }
    if (!this.draft.name.trim() && !this.source()) {
      this.draft.name = this.i18n.t(`admin.authSources.presets.${preset}`);
      this.suggestId();
    }
  }

  protected tenantChanged(): void {
    const tenant = this.draft.tenant.trim();
    this.draft.issuer = tenant ? PRESET_ISSUERS.entra.replace('<tenant>', tenant) : '';
  }

  protected suggestId(): void {
    if (this.idTouched || this.source()) return;
    this.draft.id = suggestAuthSourceId(this.draft.name);
  }

  protected addMapping(): void {
    this.draft.mappings.push({
      claim: this.draft.groups_claim.trim() || 'groups',
      value: '',
      role_key: '',
      restrict: false,
      scope: null,
    });
  }

  protected removeMapping(index: number): void {
    this.draft.mappings.splice(index, 1);
  }

  private validate(): Record<string, string> {
    const errs: Record<string, string> = {};
    const required = this.i18n.t('validation.required');
    if (!this.draft.name.trim()) errs['name'] = required;
    if (!this.source() && !isAuthSourceId(this.draft.id)) errs['id'] = this.i18n.t('admin.authSources.idInvalid');
    if (this.draft.preset === 'entra' && !isTenantGuid(this.draft.tenant)) {
      errs['tenant'] = this.i18n.t(this.draft.tenant.trim() ? 'admin.authSources.tenantInvalid' : 'validation.required');
    }
    if (!/^https:\/\/[^\s<>]+$/.test(this.draft.issuer.trim())) {
      errs['issuer'] = this.i18n.t('admin.authSources.issuerInvalid');
    } else if (this.draft.preset === 'entra' && !isTenantGuid(entraTenant(this.draft.issuer))) {
      errs['issuer'] = this.i18n.t('admin.authSources.entraIssuerInvalid');
    }
    if (!this.draft.client_id.trim()) errs['client_id'] = required;
    const badRule = this.draft.mappings.findIndex((m) => !m.claim.trim() || !m.value.trim() || !m.role_key.trim());
    if (badRule >= 0) errs['role_mapping'] = this.i18n.t('admin.authSources.ruleIncomplete', { n: badRule + 1 });
    return errs;
  }

  private body(): AuthSourceWrite {
    const mapping: RoleMappingRule[] = this.draft.mappings.map((m) => ({
      claim: m.claim.trim(),
      value: m.value.trim(),
      role_key: m.role_key.trim(),
      scope: m.restrict ? normalizeScope(m.scope) : null,
    }));
    const body: AuthSourceWrite = {
      name: this.draft.name.trim(),
      preset: this.draft.preset,
      enabled: this.draft.enabled,
      issuer: this.draft.issuer.trim(),
      client_id: this.draft.client_id.trim(),
      scopes: this.draft.scopes.split(/[\s,]+/).filter(Boolean),
      groups_claim: this.draft.groups_claim.trim() || 'groups',
      role_mapping: mapping,
      jit_provisioning: this.draft.jit_provisioning,
    };
    if (this.draft.client_secret) body.client_secret = this.draft.client_secret;
    if (!this.source()) {
      body.id = this.draft.id;
      body.kind = 'oidc';
    }
    return body;
  }

  protected async save(): Promise<void> {
    const errs = this.validate();
    this.errors.set(errs);
    this.generalError.set(errs['role_mapping'] ?? (Object.keys(errs).length ? this.i18n.t('errors.validation') : null));
    if (Object.keys(errs).length) return;
    this.busy.set(true);
    try {
      const existing = this.source();
      const result = existing
        ? await this.admin.updateAuthSource(existing.id, this.body(), { silent: true })
        : await this.admin.createAuthSource(this.body(), { silent: true });
      this.draft.client_secret = '';
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
      this.saved.emit(result);
    } catch (err) {
      const problem = problemOf(err);
      const fields = fieldErrors(problem);
      this.errors.set(fields);
      this.generalError.set(problemMessage(problem) || problem?.title || this.i18n.t('errors.generic'));
    } finally {
      this.busy.set(false);
    }
  }

  protected async test(): Promise<void> {
    const s = this.source();
    if (!s) return;
    this.testing.set(true);
    this.testResult.set(null);
    try {
      this.testResult.set(await this.admin.testAuthSource(s.id));
    } catch (err) {
      this.testResult.set({ ok: false, error: problemMessage(problemOf(err)) || this.i18n.t('errors.generic') });
    } finally {
      this.testing.set(false);
    }
  }
}
