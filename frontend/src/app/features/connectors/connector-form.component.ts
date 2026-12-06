import { Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { CheckboxModule } from 'primeng/checkbox';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectButtonModule } from 'primeng/selectbutton';
import { TagModule } from 'primeng/tag';
import { TextareaModule } from 'primeng/textarea';
import { ConnectorsApi } from '../../api/connectors.api';
import { ConnectorCreate, ConnectorInstance, ConnectorKind, ConnectorTarget, TestResult } from '../../api/models';
import { Catalog } from '../../core/catalog.service';
import { askReloadOnConflict, isConflict } from '../../core/conflict';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { ProblemError, problemMessage, problemOf } from '../../core/problem';
import { SchemaFormModel } from '../../schema-ui/json-schema';
import { SchemaFormComponent } from '../../schema-ui/schema-form.component';
import { ScheduleEditorComponent } from '../../schema-ui/schedule-editor.component';
import { SecretFieldsComponent } from '../../schema-ui/secret-fields.component';
import { SecretsModel } from '../../schema-ui/secrets';
import { ManagedWarningComponent } from '../../ui/config/managed-badge.component';
import { isConnectorId, suggestConnectorId } from '../admin/identifiers';
import {
  buildPatch,
  ConnectorDraft,
  defaultMatchRules,
  draftOf,
  matchFieldOptions,
  MatchFieldOption,
  newDraft,
  validateMatchRules,
} from './connector-model';

/**
 * Create and edit form of a connector instance: general settings, schedule, configuration (generic form from the
 * kind's `config_schema`), credentials (`secrets_schema`), reconciliation (stale threshold and guard, match rules)
 * and advanced settings; test connection with the unsaved values; delete.
 */
@Component({
  selector: 'app-connector-form',
  imports: [
    FormsModule,
    ButtonModule,
    CheckboxModule,
    InputTextModule,
    MessageModule,
    MultiSelectModule,
    SelectButtonModule,
    TagModule,
    TextareaModule,
    TranslatePipe,
    SchemaFormComponent,
    ScheduleEditorComponent,
    SecretFieldsComponent,
    ManagedWarningComponent,
  ],
  template: `
    @let k = kind();
    @let d = draft();
    @let e = errors();
    <form class="stack connector-form" (ngSubmit)="save()" novalidate data-testid="connector-form">
      @if (instance(); as inst) {
        <app-managed-warning kind="connectors" [key]="inst.id" />
      }
      @if (!k.available) {
        <p-message severity="warn" icon="pi pi-ban" data-testid="kind-unavailable">{{ 'connectors.form.kindUnavailable' | t: { module: k.module } }}</p-message>
      }

      <section class="panel">
        <h2 class="panel-title">{{ 'connectors.form.general' | t }}</h2>
        <div class="form-grid">
          <div class="field">
            <label for="cn-name" class="required">{{ 'common.name' | t }}</label>
            <input pInputText id="cn-name" name="name" [ngModel]="d.name" (ngModelChange)="setName($event)" maxlength="200" [invalid]="!!e['name']" data-testid="connector-name" />
            @if (e['name']) {
              <span class="error-text" role="alert">{{ e['name'] }}</span>
            }
          </div>
          <div class="field">
            <label for="cn-id" [class.required]="!instance()">{{ 'connectors.form.id' | t }}</label>
            @if (instance(); as inst) {
              <span class="mono" id="cn-id">{{ inst.id }}</span>
            } @else {
              <input pInputText id="cn-id" name="id" class="mono" [ngModel]="id()" (ngModelChange)="setId($event)" maxlength="63" [invalid]="!!e['id']" aria-describedby="cn-id-help" data-testid="connector-id" />
            }
            <span class="help" id="cn-id-help">{{ 'connectors.form.idHelp' | t }}</span>
            @if (e['id']) {
              <span class="error-text" role="alert">{{ e['id'] }}</span>
            }
          </div>
          <div class="field wide">
            <label for="cn-desc">{{ 'common.description' | t }}</label>
            <textarea pTextarea id="cn-desc" name="description" rows="2" [ngModel]="d.description" (ngModelChange)="patch({ description: $event })"></textarea>
          </div>
          <div class="field">
            <span class="label">{{ 'common.status' | t }}</span>
            <div class="field-check">
              <p-checkbox inputId="cn-enabled" name="enabled" [binary]="true" [ngModel]="d.enabled" (ngModelChange)="patch({ enabled: $event })" />
              <label for="cn-enabled">{{ 'connectors.form.enabled' | t }}</label>
            </div>
            <span class="help">{{ 'connectors.form.enabledHelp' | t }}</span>
          </div>
          <div class="field">
            <span class="label" id="cn-mode-label">{{ 'connectors.mode.label' | t }}</span>
            <p-selectbutton
              name="mode"
              [options]="modeOptions()"
              optionLabel="label"
              optionValue="value"
              [ngModel]="d.mode"
              (ngModelChange)="patch({ mode: $event ?? d.mode })"
              [allowEmpty]="false"
              ariaLabelledBy="cn-mode-label"
              data-testid="connector-mode"
            />
            <span class="help">{{ (d.mode === 'propose' ? 'connectors.mode.proposeHelp' : 'connectors.mode.applyHelp') | t }}</span>
          </div>
        </div>
      </section>

      <section class="panel">
        <h2 class="panel-title">{{ 'connectors.form.schedule' | t }}</h2>
        <app-schedule-editor
          [cron]="d.schedule"
          (cronChange)="patch({ schedule: $event })"
          [timezone]="d.timezone"
          (timezoneChange)="patch({ timezone: $event })"
          idPrefix="cn-schedule-"
          [serverError]="e['schedule'] || e['timezone'] || null"
        />
      </section>

      <section class="panel">
        <h2 class="panel-title">{{ 'connectors.form.configuration' | t }}</h2>
        <p class="muted small">{{ k.outbound_summary }}</p>
        <app-schema-form [model]="config()" idPrefix="cfg-" testId="connector-config" />
      </section>

      @if (secrets().entries.length) {
        <section class="panel">
          <h2 class="panel-title">{{ 'connectors.form.credentials' | t }}</h2>
          <p class="muted small">{{ 'connectors.form.credentialsHelp' | t }}</p>
          <app-secret-fields [model]="secrets()" idPrefix="sec-" [disabled]="!k.available" />
        </section>
      }

      <section class="panel">
        <h2 class="panel-title">{{ 'connectors.form.reconciliation' | t }}</h2>
        <div class="form-grid">
          <div class="field">
            <label for="cn-stale">{{ 'connectors.form.staleAfter' | t }}</label>
            <input
              pInputText
              id="cn-stale"
              name="stale_after_runs"
              type="number"
              min="1"
              max="100"
              [ngModel]="d.stale_after_runs"
              (ngModelChange)="patch({ stale_after_runs: $event })"
              [disabled]="d.stale_after_runs === null"
              [invalid]="!!e['stale_after_runs']"
            />
            <div class="field-check">
              <p-checkbox inputId="cn-stale-never" name="stale_never" [binary]="true" [ngModel]="d.stale_after_runs === null" (ngModelChange)="patch({ stale_after_runs: $event ? null : 3 })" />
              <label for="cn-stale-never">{{ 'connectors.form.staleNever' | t }}</label>
            </div>
            <span class="help">{{ 'connectors.form.staleAfterHelp' | t }}</span>
            @if (e['stale_after_runs']) {
              <span class="error-text" role="alert">{{ e['stale_after_runs'] }}</span>
            }
          </div>
          <div class="field">
            <label for="cn-guard">{{ 'connectors.form.staleGuard' | t }}</label>
            <input
              pInputText
              id="cn-guard"
              name="stale_guard_percent"
              type="number"
              min="1"
              max="100"
              [ngModel]="d.stale_guard_percent"
              (ngModelChange)="patch({ stale_guard_percent: $event })"
              [disabled]="d.stale_guard_percent === null"
              [invalid]="!!e['stale_guard_percent']"
            />
            <div class="field-check">
              <p-checkbox inputId="cn-guard-off" name="guard_off" [binary]="true" [ngModel]="d.stale_guard_percent === null" (ngModelChange)="patch({ stale_guard_percent: $event ? null : 50 })" />
              <label for="cn-guard-off">{{ 'connectors.form.staleGuardOff' | t }}</label>
            </div>
            <span class="help">{{ 'connectors.form.staleGuardHelp' | t }}</span>
            @if (e['stale_guard_percent']) {
              <span class="error-text" role="alert">{{ e['stale_guard_percent'] }}</span>
            }
          </div>
        </div>

        <h3 class="sub">{{ 'connectors.match.title' | t }}</h3>
        <p class="muted small">{{ 'connectors.match.help' | t }}</p>
        <div class="row">
          @if (d.match_rules === null) {
            <p-tag severity="secondary" [value]="'connectors.match.defaults' | t" />
            <p-button type="button" [label]="'connectors.match.customise' | t" size="small" [outlined]="true" [disabled]="!k.available" (onClick)="customiseRules()" data-testid="match-customise" />
          } @else {
            <p-tag severity="info" [value]="'connectors.match.custom' | t" />
            <p-button type="button" [label]="'connectors.match.reset' | t" size="small" [text]="true" [disabled]="!k.available" (onClick)="patch({ match_rules: null })" data-testid="match-reset" />
          }
        </div>
        @for (t of k.targets; track t.type_key) {
          @let rules = rulesOf(t);
          <fieldset class="group match" [attr.data-target]="t.type_key">
            <legend>{{ t.type_name }} <span class="muted mono small">({{ t.type_key }})</span></legend>
            <ol class="rules">
              <li class="muted small">{{ 'connectors.match.externalId' | t }}</li>
              @for (rule of rules; track $index; let i = $index) {
                @let err = e['match_rules.' + t.type_key + '.' + i];
                <li [attr.data-rule]="i">
                  @if (d.match_rules === null) {
                    <span class="mono">{{ rule.join(' + ') }}</span>
                  } @else {
                    <div class="row">
                      <p-multiselect
                        [name]="'rule-' + t.type_key + '-' + i"
                        [options]="matchOptions(t)"
                        optionLabel="label"
                        optionValue="value"
                        [ngModel]="rule"
                        (ngModelChange)="setRule(t.type_key, i, $event)"
                        [selectionLimit]="4"
                        [showToggleAll]="false"
                        display="chip"
                        [filter]="true"
                        [ariaLabel]="'connectors.match.ruleLabel' | t: { n: i + 1, type: t.type_name }"
                        [invalid]="!!err"
                        appendTo="body"
                      />
                      <p-button type="button" icon="pi pi-arrow-up" [text]="true" size="small" [disabled]="i === 0" [ariaLabel]="'connectors.match.up' | t: { n: i + 1 }" (onClick)="moveRule(t.type_key, i, -1)" />
                      <p-button type="button" icon="pi pi-arrow-down" [text]="true" size="small" [disabled]="i === rules.length - 1" [ariaLabel]="'connectors.match.down' | t: { n: i + 1 }" (onClick)="moveRule(t.type_key, i, 1)" />
                      <p-button type="button" icon="pi pi-trash" [text]="true" size="small" severity="danger" [ariaLabel]="'connectors.match.remove' | t: { n: i + 1 }" (onClick)="removeRule(t.type_key, i)" />
                    </div>
                    @if (err) {
                      <span class="error-text" role="alert">{{ err }}</span>
                    }
                  }
                </li>
              } @empty {
                @if (d.match_rules !== null) {
                  <li class="muted small">{{ 'connectors.match.linkOnly' | t }}</li>
                }
              }
            </ol>
            @if (d.match_rules !== null) {
              <p-button type="button" icon="pi pi-plus" [label]="'connectors.match.add' | t" size="small" [outlined]="true" (onClick)="addRule(t.type_key)" [attr.data-testid]="'match-add-' + t.type_key" />
            }
            @if (e['match_rules.' + t.type_key]; as typeErr) {
              <span class="error-text" role="alert">{{ typeErr }}</span>
            }
          </fieldset>
        }
        @if (e['match_rules']) {
          <span class="error-text" role="alert">{{ e['match_rules'] }}</span>
        }
      </section>

      <section class="panel">
        <h2 class="panel-title">{{ 'connectors.form.advanced' | t }}</h2>
        <div class="form-grid">
          <div class="field">
            <label for="cn-timeout">{{ 'connectors.form.timeout' | t }}</label>
            <input pInputText id="cn-timeout" name="timeout_seconds" type="number" min="60" max="86400" [ngModel]="d.timeout_seconds" (ngModelChange)="patch({ timeout_seconds: $event })" [invalid]="!!e['timeout_seconds']" />
            <span class="help">{{ 'connectors.form.timeoutHelp' | t }}</span>
            @if (e['timeout_seconds']) {
              <span class="error-text" role="alert">{{ e['timeout_seconds'] }}</span>
            }
          </div>
        </div>
      </section>

      @if (generalError()) {
        <p-message severity="error" data-testid="connector-form-error"><span class="pre">{{ generalError() }}</span></p-message>
      }
      @if (testResult(); as r) {
        <div class="panel test-result" [class.ok]="r.ok" role="status" data-testid="connector-test-result">
          <div class="row">
            <p-tag [severity]="r.ok ? 'success' : 'danger'" [value]="(r.ok ? 'connectors.test.ok' : 'connectors.test.failed') | t" />
            <span>{{ r.message }}</span>
            <span class="muted small">{{ r.duration_ms }} ms</span>
          </div>
          @if (r.details.length) {
            <dl class="kv small">
              @for (det of r.details; track $index) {
                <dt>{{ det.label }}</dt>
                <dd class="mono">{{ det.value }}</dd>
              }
            </dl>
          }
        </div>
      }

      <div class="form-actions">
        @if (instance()) {
          <p-button type="button" [label]="'common.delete' | t" icon="pi pi-trash" severity="danger" [text]="true" (onClick)="remove()" data-testid="connector-delete" />
          <span class="spacer"></span>
        }
        @if (k.supports_test) {
          <p-button type="button" [label]="'connectors.test.action' | t" icon="pi pi-bolt" severity="secondary" [outlined]="true" [loading]="testing()" [disabled]="!k.available" (onClick)="test()" data-testid="connector-test" />
        }
        <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="cancelled.emit()" />
        <p-button type="submit" [label]="(instance() ? 'common.save' : 'common.create') | t" icon="pi pi-check" [loading]="saving()" data-testid="connector-save" />
      </div>
    </form>
  `,
  styles: `
    h3.sub {
      margin: 1rem 0 0.25rem;
      font-size: 0.95rem;
    }
    fieldset.match {
      margin-top: 0.5rem;
    }
    ol.rules {
      margin: 0 0 0.5rem;
      padding-left: 1.4rem;
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
      p-multiselect {
        min-width: 18rem;
      }
    }
    .test-result {
      border-left: 4px solid var(--p-red-500);
      &.ok {
        border-left-color: var(--p-green-500);
      }
      dl {
        margin-top: 0.5rem;
      }
    }
    .pre {
      white-space: pre-line;
    }
    app-managed-warning:not(:empty) {
      display: block;
    }
  `,
})
export class ConnectorFormComponent {
  private readonly api = inject(ConnectorsApi);
  private readonly i18n = inject(I18n);
  private readonly catalog = inject(Catalog);
  private readonly confirm = inject(ConfirmationService);
  private readonly toast = inject(MessageService);

  readonly kind = input.required<ConnectorKind>();
  /** null = create. */
  readonly instance = input<ConnectorInstance | null>(null);
  readonly saved = output<ConnectorInstance>();
  readonly deleted = output<string>();
  readonly cancelled = output<void>();
  /** The stored version changed on the server (conflict → reload requested). */
  readonly reloadRequested = output<void>();

  protected readonly draft = signal<ConnectorDraft>({
    name: '',
    description: '',
    enabled: true,
    mode: 'apply',
    schedule: null,
    timezone: 'UTC',
    stale_after_runs: 3,
    stale_guard_percent: 50,
    timeout_seconds: 3600,
    match_rules: null,
  });
  protected readonly id = signal('');
  private idEdited = false;
  protected readonly config = signal(new SchemaFormModel({ type: 'object' }));
  protected readonly secrets = signal(new SecretsModel(null));
  protected readonly errors = signal<Record<string, string>>({});
  protected readonly generalError = signal<string | null>(null);
  protected readonly saving = signal(false);
  protected readonly testing = signal(false);
  protected readonly testResult = signal<TestResult | null>(null);

  protected readonly modeOptions = computed(() => {
    this.i18n.lang();
    return [
      { value: 'apply', label: this.i18n.t('connectors.mode.apply') },
      { value: 'propose', label: this.i18n.t('connectors.mode.propose') },
    ];
  });

  constructor() {
    void this.catalog.loadTypes().catch(() => undefined);
    // (Re)initialise when the kind or the stored instance changes.
    effect(() => {
      const kind = this.kind();
      const instance = this.instance();
      untracked(() => this.init(kind, instance));
    });
  }

  private init(kind: ConnectorKind, instance: ConnectorInstance | null): void {
    this.draft.set(instance ? draftOf(instance) : newDraft(kind));
    this.id.set(instance?.id ?? '');
    this.idEdited = false;
    const config = new SchemaFormModel(kind.config_schema, instance?.config ?? null, !instance);
    config.setDisabled(!kind.available);
    this.config.set(config);
    this.secrets.set(new SecretsModel(kind.secrets_schema, instance?.secrets_set ?? []));
    this.errors.set({});
    this.generalError.set(null);
    this.testResult.set(null);
  }

  protected patch(change: Partial<ConnectorDraft>): void {
    this.draft.update((d) => ({ ...d, ...change }));
    const keys = Object.keys(change);
    if (keys.some((k) => this.errors()[k])) {
      const next = { ...this.errors() };
      for (const k of keys) delete next[k];
      this.errors.set(next);
    }
  }

  protected setName(name: string): void {
    this.patch({ name });
    if (!this.instance() && !this.idEdited) this.id.set(suggestConnectorId(name));
  }

  protected setId(id: string): void {
    this.idEdited = true;
    this.id.set(id);
  }

  /* Match rules */

  protected rulesOf(target: ConnectorTarget): string[][] {
    const custom = this.draft().match_rules;
    if (custom) return custom[target.type_key] ?? [];
    return this.instance()?.effective_match_rules?.[target.type_key] ?? target.match_rules;
  }

  protected matchOptions(target: ConnectorTarget): MatchFieldOption[] {
    return matchFieldOptions(target, this.catalog.type(target.type_key), this.rulesOf(target));
  }

  protected customiseRules(): void {
    const kind = this.kind();
    const base = this.instance()?.effective_match_rules ?? defaultMatchRules(kind);
    const rules: Record<string, string[][]> = {};
    for (const t of kind.targets) rules[t.type_key] = (base[t.type_key] ?? t.match_rules).map((r) => [...r]);
    this.patch({ match_rules: rules });
  }

  private updateRules(type: string, fn: (rules: string[][]) => string[][]): void {
    const current = this.draft().match_rules ?? {};
    this.patch({ match_rules: { ...current, [type]: fn((current[type] ?? []).map((r) => [...r])) } });
    const prefix = `match_rules.${type}`;
    const next = Object.fromEntries(Object.entries(this.errors()).filter(([k]) => !k.startsWith(prefix)));
    this.errors.set(next);
  }

  protected setRule(type: string, index: number, fields: string[]): void {
    this.updateRules(type, (rules) => rules.map((r, i) => (i === index ? [...(fields ?? [])] : r)));
  }

  protected addRule(type: string): void {
    this.updateRules(type, (rules) => [...rules, []]);
  }

  protected removeRule(type: string, index: number): void {
    this.updateRules(type, (rules) => rules.filter((_, i) => i !== index));
  }

  protected moveRule(type: string, index: number, delta: number): void {
    this.updateRules(type, (rules) => {
      const j = index + delta;
      if (j < 0 || j >= rules.length) return rules;
      const next = [...rules];
      [next[index], next[j]] = [next[j], next[index]];
      return next;
    });
  }

  /* Validation, save, test, delete */

  private validateGeneral(): Record<string, string> {
    const d = this.draft();
    const errors: Record<string, string> = {};
    if (!d.name.trim()) errors['name'] = this.i18n.t('validation.required');
    if (!this.instance() && !isConnectorId(this.id())) errors['id'] = this.i18n.t('connectors.form.idInvalid');
    const range = (key: 'stale_after_runs' | 'stale_guard_percent', min: number, max: number) => {
      const v = d[key];
      if (v !== null && (!Number.isInteger(v) || v < min || v > max)) errors[key] = this.i18n.t('connectors.form.range', { min, max });
    };
    range('stale_after_runs', 1, 100);
    range('stale_guard_percent', 1, 100);
    if (!Number.isInteger(d.timeout_seconds) || d.timeout_seconds < 60 || d.timeout_seconds > 86400) {
      errors['timeout_seconds'] = this.i18n.t('connectors.form.range', { min: 60, max: 86400 });
    }
    if (d.schedule !== null && !d.schedule.trim()) errors['schedule'] = this.i18n.t('schedule.cronRequired');
    for (const [k, key] of Object.entries(validateMatchRules(d.match_rules ?? {}))) errors[k] = this.i18n.t(`connectors.match.${key}`);
    return errors;
  }

  /** Runs every client check; false when something must be corrected. */
  private validateAll(): boolean {
    const general = this.validateGeneral();
    this.errors.set(general);
    const configOk = this.kind().available ? this.config().validate() : true;
    const secretsOk = this.secrets().validate();
    const ok = !Object.keys(general).length && configOk && secretsOk;
    this.generalError.set(ok ? null : this.i18n.t('errors.validation'));
    return ok;
  }

  /** Maps a 422/409 problem onto the form controls; the rest becomes the general message. */
  private applyProblem(err: unknown): void {
    const p = problemOf(err);
    let rest: ProblemError[] = p?.errors ?? [];
    rest = this.config().applyServerErrors(rest, 'config');
    rest = this.secrets().applyServerErrors(rest);
    const byField: Record<string, string> = {};
    for (const e of rest) {
      if (e.field) byField[e.field] = byField[e.field] ? `${byField[e.field]}; ${e.message}` : e.message;
    }
    this.errors.set(byField);
    const general = rest.filter((e) => !e.field).map((e) => e.message);
    const hasFieldErrors = (p?.errors ?? []).length > general.length;
    const detail = p?.detail && p.detail !== p.title ? p.detail : null;
    this.generalError.set(
      [hasFieldErrors ? this.i18n.t('errors.validation') : null, detail, ...general].filter(Boolean).join('\n') ||
        problemMessage(p) ||
        p?.title ||
        this.i18n.t('errors.generic'),
    );
  }

  protected async save(): Promise<void> {
    if (this.saving() || !this.validateAll()) return;
    const kind = this.kind();
    const instance = this.instance();
    const d = this.draft();
    this.saving.set(true);
    try {
      let result: ConnectorInstance;
      if (!instance) {
        const body: ConnectorCreate = {
          id: this.id(),
          kind: kind.key,
          name: d.name.trim(),
          description: d.description.trim() || undefined,
          enabled: d.enabled,
          mode: d.mode,
          schedule: d.schedule,
          timezone: d.timezone,
          stale_after_runs: d.stale_after_runs,
          stale_guard_percent: d.stale_guard_percent,
          timeout_seconds: d.timeout_seconds,
          match_rules: d.match_rules,
          config: this.config().value(),
        };
        const secrets = this.secrets().newValues();
        if (Object.keys(secrets).length) body.secrets = secrets;
        result = await this.api.create(body, { silent: true });
        this.toast.add({ severity: 'success', summary: this.i18n.t('connectors.created', { name: result.name }), life: 3000 });
      } else {
        const config = kind.available && this.config().form.dirty ? this.config().value() : null;
        const patch = buildPatch(instance, d, config, this.secrets().value());
        if (!Object.keys(patch).length) {
          this.toast.add({ severity: 'info', summary: this.i18n.t('connectors.noChanges'), life: 3000 });
          return;
        }
        result = await this.api.update(instance.id, instance.version, patch, { silent: true });
        this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
      }
      this.saved.emit(result);
    } catch (err) {
      if (instance && isConflict(err) && problemOf(err)?.['run_id'] === undefined) {
        if (await askReloadOnConflict(this.confirm, this.i18n)) this.reloadRequested.emit();
        return;
      }
      this.applyProblem(err);
    } finally {
      this.saving.set(false);
    }
  }

  protected async test(): Promise<void> {
    const kind = this.kind();
    const instance = this.instance();
    const configOk = this.config().validate();
    const secretsOk = this.secrets().validate();
    if (!configOk || !secretsOk) {
      this.generalError.set(this.i18n.t('errors.validation'));
      return;
    }
    this.testing.set(true);
    this.testResult.set(null);
    this.generalError.set(null);
    try {
      const result = instance
        ? await this.api.test(
            instance.id,
            {
              ...(this.config().form.dirty ? { config: this.config().value() } : {}),
              ...(this.secrets().dirty() ? { secrets: this.secrets().value() } : {}),
            },
            { silent: true },
          )
        : await this.api.testKind(
            kind.key,
            {
              config: this.config().value(),
              ...(Object.keys(this.secrets().newValues()).length ? { secrets: this.secrets().newValues() } : {}),
            },
            { silent: true },
          );
      this.testResult.set(result);
    } catch (err) {
      this.applyProblem(err);
    } finally {
      this.testing.set(false);
    }
  }

  protected remove(): void {
    const instance = this.instance();
    if (!instance) return;
    this.confirm.confirm({
      header: this.i18n.t('connectors.delete.title'),
      message: this.i18n.t('connectors.delete.message', { name: instance.name }),
      icon: 'pi pi-exclamation-triangle',
      acceptLabel: this.i18n.t('common.delete'),
      rejectLabel: this.i18n.t('common.cancel'),
      acceptButtonProps: { severity: 'danger' },
      rejectButtonProps: { severity: 'secondary', text: true },
      accept: async () => {
        try {
          await this.api.delete(instance.id);
          this.toast.add({ severity: 'success', summary: this.i18n.t('connectors.deleted', { name: instance.name }), life: 3000 });
          this.deleted.emit(instance.id);
        } catch {
          // The global error handler shows the problem (409 while a run is active).
        }
      },
    });
  }
}
