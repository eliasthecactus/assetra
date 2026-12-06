import { Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { DrawerModule } from 'primeng/drawer';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { TextareaModule } from 'primeng/textarea';
import { map } from 'rxjs';
import { ProposalQuery, ProposalsApi, ConnectorsApi } from '../../api/connectors.api';
import {
  ConnectorInstance,
  ConnectorProposal,
  CRITICALITIES,
  DEFAULT_STATUSES,
  EffectiveField,
  ProposalAccept,
  ProposalKind,
  ProposalResult,
  ProposalStatus,
} from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { AttributesForm, buildAttributesForm, patchAttributes } from '../../schema-ui/attributes-form';
import { DynamicFormComponent } from '../../schema-ui/dynamic-form.component';
import { FieldInputComponent } from '../../schema-ui/field-input.component';
import { DiffViewComponent } from '../admin/diff-view.component';
import { ContextListComponent } from './context-list.component';
import { ReviewCount } from './review-count.service';

const PAGE = 50;
const STATUSES: (ProposalStatus | 'all')[] = ['open', 'accepted', 'rejected', 'obsolete', 'all'];

/** Review queue filters as mirrored in the URL. */
export interface ReviewFilters {
  status: ProposalStatus | 'all';
  connector: string | null;
  type: string | null;
  kind: ProposalKind | null;
  q: string | null;
}

export function parseReviewFilters(p: Record<string, string | undefined>): ReviewFilters {
  const status = STATUSES.includes(p['status'] as ProposalStatus) ? (p['status'] as ProposalStatus | 'all') : 'open';
  const kind = p['kind'] === 'create' || p['kind'] === 'link' ? p['kind'] : null;
  return { status, connector: p['connector'] || null, type: p['type'] || null, kind, q: p['q'] || null };
}

export function reviewQuery(f: ReviewFilters, cursor: string | null = null): ProposalQuery {
  return { status: f.status, connector_id: f.connector, type: f.type, kind: f.kind, q: f.q, limit: PAGE, cursor };
}

/** Accept dialog state: reason and, for create proposals, overrides written as manual values. */
interface AcceptDraft {
  proposal: ConnectorProposal;
  reason: string;
  name: string;
  status: string | null;
  criticality: string | null;
  org_unit_id: string | null;
  owner_id: string | null;
  location_id: string | null;
  tags: string[];
  fields: EffectiveField[];
  attributes: AttributesForm | null;
}

/** `/connectors/review`: proposals of connectors in propose mode; accept or reject, single and in bulk. */
@Component({
  selector: 'app-review-queue-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    DialogModule,
    DrawerModule,
    InputTextModule,
    MessageModule,
    MultiSelectModule,
    SelectModule,
    TableModule,
    TagModule,
    TextareaModule,
    CanDirective,
    TranslatePipe,
    DiffViewComponent,
    DynamicFormComponent,
    FieldInputComponent,
    ContextListComponent,
  ],
  template: `
    @let f = filters();
    <section class="page">
      <nav class="small" [attr.aria-label]="'connectors.breadcrumb' | t">
        <a routerLink="/connectors">{{ 'connectors.title' | t }}</a>
      </nav>
      <header class="page-header">
        <div class="title">
          <h1>{{ 'connectors.review.title' | t }}</h1>
          <span class="muted" aria-live="polite">{{ 'connectors.review.count' | t: { n: total() } }}</span>
        </div>
      </header>
      <p class="muted">{{ 'connectors.review.intro' | t }}</p>

      <div class="toolbar panel row" role="search" [attr.aria-label]="'assets.filters' | t">
        <input pInputText type="search" [placeholder]="'connectors.review.search' | t" [attr.aria-label]="'common.search' | t" [(ngModel)]="qText" (keydown.enter)="update({ q: qText.trim() || null })" data-testid="review-search" />
        <p-select [options]="statusOptions()" optionLabel="label" optionValue="value" [ngModel]="f.status" (ngModelChange)="update({ status: $event ?? 'open' })" [ariaLabel]="'common.status' | t" data-testid="review-status" />
        <p-select [options]="connectorOptions()" optionLabel="label" optionValue="value" [ngModel]="f.connector" (ngModelChange)="update({ connector: $event ?? null })" [showClear]="true" [placeholder]="'connectors.review.allConnectors' | t" [ariaLabel]="'connectors.review.connector' | t" data-testid="review-connector" />
        <p-select [options]="kindOptions()" optionLabel="label" optionValue="value" [ngModel]="f.kind" (ngModelChange)="update({ kind: $event ?? null })" [showClear]="true" [placeholder]="'connectors.review.allKinds' | t" [ariaLabel]="'connectors.review.kind' | t" data-testid="review-kind" />
        <p-select [options]="typeOptions()" optionLabel="label" optionValue="value" [ngModel]="f.type" (ngModelChange)="update({ type: $event ?? null })" [showClear]="true" [filter]="true" [placeholder]="'assets.allTypes' | t" [ariaLabel]="'common.type' | t" />
      </div>

      @if (selection().length) {
        <div class="bulkbar panel row" role="region" [attr.aria-label]="'connectors.review.bulk' | t" data-testid="review-bulkbar">
          <strong>{{ 'assets.bulk.selected' | t: { n: selection().length } }}</strong>
          <p-button *can="['connectors:review', 'assets:write']" [label]="'connectors.review.acceptSelected' | t" icon="pi pi-check" size="small" [loading]="bulkBusy()" (onClick)="openBulk('accept')" data-testid="review-bulk-accept" />
          <p-button *can="'connectors:review'" [label]="'connectors.review.rejectSelected' | t" icon="pi pi-times" size="small" severity="danger" [outlined]="true" [loading]="bulkBusy()" (onClick)="openBulk('reject')" data-testid="review-bulk-reject" />
          <p-button [label]="'assets.bulk.clear' | t" size="small" severity="secondary" [text]="true" (onClick)="selection.set([])" />
        </div>
      }
      @if (bulkResults(); as results) {
        <p-message [severity]="bulkFailed() ? 'warn' : 'success'" data-testid="review-bulk-results">
          <div>
            <div>{{ 'connectors.review.bulkSummary' | t: { ok: results.length - bulkFailed(), failed: bulkFailed() } }}</div>
            <ul class="results">
              @for (r of failedResults(); track r.id) {
                <li>{{ nameOf(r.id) }}: {{ r.error ?? r.status }}</li>
              }
            </ul>
          </div>
        </p-message>
      }
      @if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      }

      <p-table
        [value]="items()"
        dataKey="id"
        [selection]="selection()"
        (selectionChange)="selection.set($event)"
        [loading]="loading()"
        styleClass="dense"
        [rowHover]="true"
        data-testid="review-table"
      >
        <ng-template #header>
          <tr>
            @if (canReview()) {
              <th scope="col" class="check-col"><p-tableHeaderCheckbox [ariaLabel]="'assets.bulk.selectAll' | t" /></th>
            }
            <th scope="col">{{ 'connectors.review.kind' | t }}</th>
            <th scope="col">{{ 'common.name' | t }}</th>
            <th scope="col">{{ 'common.type' | t }}</th>
            <th scope="col">{{ 'connectors.review.connector' | t }}</th>
            <th scope="col">{{ 'connectors.review.matchedBy' | t }}</th>
            <th scope="col">{{ 'connectors.review.updated' | t }}</th>
            <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
          </tr>
        </ng-template>
        <ng-template #body let-p>
          <tr [attr.data-proposal]="p.id">
            @if (canReview()) {
              <td class="check-col"><p-tableCheckbox [value]="p" [disabled]="p.status !== 'open'" [ariaLabel]="'assets.bulk.selectRow' | t: { name: p.name }" /></td>
            }
            <td>
              <p-tag [severity]="p.kind === 'create' ? 'success' : 'info'" [value]="'connectors.review.kinds.' + p.kind | t" />
              @if (p.status !== 'open') {
                <p-tag severity="secondary" [value]="'connectors.review.statuses.' + p.status | t" />
              }
            </td>
            <td>
              <button type="button" class="link-button" (click)="open(p)" [attr.data-testid]="'proposal-' + p.id">{{ p.name }}</button>
              @if (p.target; as t) {
                <div class="small muted">→ <a [routerLink]="['/assets', t.id]">{{ t.name }}</a></div>
              }
              <div class="mono small muted">{{ p.external_id }}</div>
            </td>
            <td>{{ p.type_name }}</td>
            <td><a [routerLink]="['/connectors', p.connector.id]">{{ p.connector.name }}</a></td>
            <td class="mono small">{{ p.matched_by?.join(' + ') ?? '–' }}</td>
            <td class="nowrap">{{ i18n.dateTime(p.updated_at) }}</td>
            <td class="nowrap">
              @if (p.status === 'open') {
                <p-button *can="['connectors:review', 'assets:write']" icon="pi pi-check" [text]="true" size="small" severity="success" [ariaLabel]="'connectors.review.acceptNamed' | t: { name: p.name }" (onClick)="openAccept(p)" [attr.data-testid]="'accept-' + p.id" />
                <p-button *can="'connectors:review'" icon="pi pi-times" [text]="true" size="small" severity="danger" [ariaLabel]="'connectors.review.rejectNamed' | t: { name: p.name }" (onClick)="openReject([p])" [attr.data-testid]="'reject-' + p.id" />
              } @else if (p.result_asset_id) {
                <a [routerLink]="['/assets', p.result_asset_id]" class="small">{{ 'connectors.review.openAsset' | t }}</a>
              }
            </td>
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr>
            <td colspan="8" class="empty">{{ (loading() ? 'common.loading' : 'connectors.review.empty') | t }}</td>
          </tr>
        </ng-template>
      </p-table>
      @if (cursor()) {
        <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="load(true)" />
      }
    </section>

    <p-drawer [visible]="!!detail()" (visibleChange)="!$event && detail.set(null)" position="right" [style]="{ width: 'min(36rem, 100vw)' }" [header]="detail()?.name ?? ''">
      @if (detail(); as p) {
        <div class="stack" data-testid="proposal-detail">
          <div class="row">
            <p-tag [severity]="p.kind === 'create' ? 'success' : 'info'" [value]="'connectors.review.kinds.' + p.kind | t" />
            <p-tag severity="secondary" [value]="'connectors.review.statuses.' + p.status | t" />
            <span class="muted small">{{ p.type_name }} · {{ p.connector.name }}</span>
          </div>
          <p class="small">{{ (p.kind === 'create' ? 'connectors.review.createHelp' : 'connectors.review.linkHelp') | t }}</p>
          @if (p.target; as t) {
            <dl class="kv small">
              <dt>{{ 'connectors.review.target' | t }}</dt>
              <dd><a [routerLink]="['/assets', t.id]">{{ t.name }}</a></dd>
              <dt>{{ 'connectors.review.matchedBy' | t }}</dt>
              <dd class="mono">{{ p.matched_by?.join(' + ') ?? '–' }}</dd>
            </dl>
          }
          <h3>{{ 'connectors.review.changes' | t }}</h3>
          @if (hasKeys(p.changes)) {
            <app-diff-view [diff]="p.changes" />
          } @else {
            <p class="muted small">{{ 'connectors.review.noChanges' | t }}</p>
          }
          <h3>{{ 'connectors.review.values' | t }}</h3>
          <app-diff-view [diff]="valuesOf(p)" />
          @if (p.relations.length) {
            <h3>{{ 'connectors.relations' | t }}</h3>
            <ul class="relations">
              @for (r of p.relations; track $index) {
                <li [class.muted]="!r.resolvable">
                  <span class="mono small">{{ r.type_key }}</span> {{ r.direction === 'out' ? '→' : '←' }}
                  @if (r.other.id) {
                    <a [routerLink]="['/assets', r.other.id]">{{ r.other.name }}</a>
                  } @else {
                    {{ r.other.name }}
                  }
                  @if (!r.resolvable) {
                    <span class="small">({{ 'connectors.review.unresolvable' | t }})</span>
                  }
                </li>
              }
            </ul>
          }
          <h3>{{ 'connectors.context' | t }}</h3>
          <app-context-list [context]="p.context" />
          <dl class="kv small">
            <dt>{{ 'connectors.externalId' | t }}</dt>
            <dd class="mono">{{ p.external_id }}</dd>
            <dt>{{ 'connectors.review.lastRun' | t }}</dt>
            <dd><a [routerLink]="['/connectors', p.connector.id, 'runs', p.last_run_id]">{{ i18n.dateTime(p.updated_at) }}</a></dd>
            @if (p.decided_at) {
              <dt>{{ 'connectors.review.decided' | t }}</dt>
              <dd>{{ i18n.dateTime(p.decided_at) }} · {{ p.decided_by?.display_name ?? '' }}</dd>
              @if (p.decision_comment) {
                <dt>{{ 'common.reason' | t }}</dt>
                <dd>{{ p.decision_comment }}</dd>
              }
            }
          </dl>
          @if (p.status === 'open') {
            <div class="form-actions">
              <p-button *can="'connectors:review'" [label]="'connectors.review.reject' | t" icon="pi pi-times" severity="danger" [outlined]="true" (onClick)="openReject([p])" />
              <p-button *can="['connectors:review', 'assets:write']" [label]="'connectors.review.accept' | t" icon="pi pi-check" (onClick)="openAccept(p)" data-testid="detail-accept" />
            </div>
          }
        </div>
      }
    </p-drawer>

    <p-dialog [visible]="!!accepting()" (visibleChange)="!$event && accepting.set(null)" [modal]="true" [header]="'connectors.review.acceptTitle' | t" [style]="{ width: 'min(44rem, 95vw)' }">
      @if (accepting(); as a) {
        <form class="stack" (ngSubmit)="accept()" data-testid="accept-form">
          <p>{{ 'connectors.review.acceptConfirm' | t: { name: a.proposal.name } }}</p>
          @if (a.proposal.kind === 'create') {
            <fieldset class="group">
              <legend>{{ 'connectors.review.overrides' | t }}</legend>
              <p class="help small muted">{{ 'connectors.review.overridesHelp' | t }}</p>
              <div class="form-grid">
                <div class="field">
                  <label for="ov-name">{{ 'common.name' | t }}</label>
                  <input pInputText id="ov-name" name="name" [(ngModel)]="a.name" />
                </div>
                <div class="field">
                  <label for="ov-status">{{ 'common.status' | t }}</label>
                  <p-select inputId="ov-status" name="status" [options]="statusChoices(a.proposal.type_key)" optionLabel="label" optionValue="value" [(ngModel)]="a.status" [showClear]="true" [placeholder]="'connectors.review.fromConnector' | t" appendTo="body" />
                </div>
                <div class="field">
                  <label for="ov-crit">{{ 'criticality.label' | t }}</label>
                  <p-select inputId="ov-crit" name="criticality" [options]="criticalityOptions()" optionLabel="label" optionValue="value" [(ngModel)]="a.criticality" [showClear]="true" [placeholder]="'common.notSet' | t" appendTo="body" />
                </div>
                <div class="field">
                  <label for="ov-org">{{ 'assets.col.orgUnit' | t }}</label>
                  <p-select inputId="ov-org" name="org_unit" [options]="orgUnitOptions()" optionLabel="label" optionValue="value" [(ngModel)]="a.org_unit_id" [showClear]="true" [filter]="true" [placeholder]="'common.notSet' | t" appendTo="body" />
                </div>
                <div class="field">
                  <label for="ov-owner">{{ 'assets.col.owner' | t }}</label>
                  <app-field-input inputId="ov-owner" name="owner" [field]="ownerField" [(ngModel)]="a.owner_id" />
                </div>
                <div class="field">
                  <label for="ov-location">{{ 'assets.col.location' | t }}</label>
                  <app-field-input inputId="ov-location" name="location" [field]="locationField" [(ngModel)]="a.location_id" />
                </div>
                <div class="field wide">
                  <label for="ov-tags">{{ 'assets.col.tags' | t }}</label>
                  <p-multiselect inputId="ov-tags" name="tags" [options]="tagOptions()" optionLabel="label" optionValue="value" [(ngModel)]="a.tags" display="chip" [filter]="true" appendTo="body" />
                </div>
              </div>
              @if (a.attributes && a.fields.length) {
                <details>
                  <summary>{{ 'connectors.review.attributes' | t }}</summary>
                  <app-dynamic-form [fields]="a.fields" [form]="a.attributes" [redacted]="a.proposal.redacted_fields" idPrefix="ov-attr-" />
                </details>
              }
            </fieldset>
          }
          <div class="field">
            <label for="accept-reason">{{ 'common.reason' | t }}</label>
            <input pInputText id="accept-reason" name="reason" [(ngModel)]="a.reason" />
            <span class="help">{{ 'common.reasonHint' | t }}</span>
          </div>
          @if (actionError()) {
            <p-message severity="error"><span class="pre">{{ actionError() }}</span></p-message>
          }
          <div class="form-actions">
            <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="accepting.set(null)" />
            <p-button type="submit" [label]="'connectors.review.accept' | t" icon="pi pi-check" [loading]="actionBusy()" data-testid="accept-confirm" />
          </div>
        </form>
      }
    </p-dialog>

    <p-dialog [visible]="!!rejecting()" (visibleChange)="!$event && rejecting.set(null)" [modal]="true" [header]="'connectors.review.rejectTitle' | t" [style]="{ width: 'min(30rem, 95vw)' }">
      @if (rejecting(); as list) {
        <form class="stack" (ngSubmit)="reject()" data-testid="reject-form">
          <p>{{ (list.length === 1 ? 'connectors.review.rejectConfirm' : 'connectors.review.rejectConfirmMany') | t: { name: list[0].name, n: list.length } }}</p>
          <p class="small muted">{{ 'connectors.review.rejectHelp' | t }}</p>
          <div class="field">
            <label for="reject-comment">{{ 'connectors.review.comment' | t }}</label>
            <textarea pTextarea id="reject-comment" name="comment" rows="3" [(ngModel)]="rejectComment"></textarea>
          </div>
          @if (actionError()) {
            <p-message severity="error"><span class="pre">{{ actionError() }}</span></p-message>
          }
          <div class="form-actions">
            <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="rejecting.set(null)" />
            <p-button type="submit" [label]="'connectors.review.reject' | t" icon="pi pi-times" severity="danger" [loading]="actionBusy()" data-testid="reject-confirm" />
          </div>
        </form>
      }
    </p-dialog>

    <p-dialog [visible]="bulkAccepting()" (visibleChange)="bulkAccepting.set($event)" [modal]="true" [header]="'connectors.review.acceptTitle' | t" [style]="{ width: 'min(30rem, 95vw)' }">
      <form class="stack" (ngSubmit)="acceptBulk()" data-testid="bulk-accept-form">
        <p>{{ 'connectors.review.acceptConfirmMany' | t: { n: selection().length } }}</p>
        <div class="field">
          <label for="bulk-reason">{{ 'common.reason' | t }}</label>
          <input pInputText id="bulk-reason" name="reason" [(ngModel)]="bulkReason" />
          <span class="help">{{ 'common.reasonHint' | t }}</span>
        </div>
        <div class="form-actions">
          <p-button type="button" [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="bulkAccepting.set(false)" />
          <p-button type="submit" [label]="'connectors.review.accept' | t" icon="pi pi-check" [loading]="bulkBusy()" data-testid="bulk-accept-confirm" />
        </div>
      </form>
    </p-dialog>
  `,
  styles: `
    .toolbar input {
      min-width: 14rem;
    }
    .check-col {
      width: 2.5rem;
    }
    .results,
    .relations {
      margin: 0.25rem 0 0;
      padding-left: 1.2rem;
    }
    h3 {
      font-size: 0.95rem;
      margin-top: 0.5rem;
    }
    .pre {
      white-space: pre-line;
    }
  `,
})
export class ReviewQueuePage {
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly api = inject(ProposalsApi);
  private readonly connectorsApi = inject(ConnectorsApi);
  private readonly toast = inject(MessageService);
  private readonly session = inject(Session);
  private readonly reviewCount = inject(ReviewCount);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  protected readonly filters = toSignal(
    this.route.queryParams.pipe(map((p) => parseReviewFilters(p as Record<string, string | undefined>))),
    { initialValue: parseReviewFilters({}) },
  );
  protected readonly items = signal<ConnectorProposal[]>([]);
  protected readonly total = signal(0);
  protected readonly cursor = signal<string | null>(null);
  protected readonly loading = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly selection = signal<ConnectorProposal[]>([]);
  protected readonly connectors = signal<ConnectorInstance[]>([]);
  protected readonly detail = signal<ConnectorProposal | null>(null);
  protected readonly accepting = signal<AcceptDraft | null>(null);
  protected readonly rejecting = signal<ConnectorProposal[] | null>(null);
  protected readonly bulkAccepting = signal(false);
  protected readonly actionBusy = signal(false);
  protected readonly actionError = signal<string | null>(null);
  protected readonly bulkBusy = signal(false);
  protected readonly bulkResults = signal<ProposalResult[] | null>(null);
  private readonly bulkNames = new Map<string, string>();
  protected qText = '';
  protected rejectComment = '';
  protected bulkReason = '';
  private seq = 0;

  protected readonly ownerField: EffectiveField = { name: 'owner_id', type: 'principal_ref', inherited_from: '', custom: false };
  protected readonly locationField: EffectiveField = { name: 'location_id', type: 'asset_ref', inherited_from: '', custom: false };

  protected readonly canReview = computed(() => this.session.has('connectors:review'));
  protected readonly bulkFailed = computed(() => (this.bulkResults() ?? []).filter((r) => !r.ok).length);
  protected readonly failedResults = computed(() => (this.bulkResults() ?? []).filter((r) => !r.ok));
  protected readonly statusOptions = computed(() => {
    this.i18n.lang();
    return STATUSES.map((s) => ({ value: s, label: this.i18n.t(`connectors.review.statuses.${s}`) }));
  });
  protected readonly kindOptions = computed(() => {
    this.i18n.lang();
    return (['create', 'link'] as ProposalKind[]).map((k) => ({ value: k, label: this.i18n.t(`connectors.review.kinds.${k}`) }));
  });
  protected readonly connectorOptions = computed(() => this.connectors().map((c) => ({ value: c.id, label: c.name })));
  protected readonly typeOptions = computed(() => this.catalog.concreteTypes().map((t) => ({ value: t.key, label: t.name })));
  protected readonly criticalityOptions = computed(() => {
    this.i18n.lang();
    return CRITICALITIES.map((c) => ({ value: c, label: this.i18n.criticality(c) }));
  });
  protected readonly orgUnitOptions = computed(() => this.catalog.orgUnits().map((o) => ({ value: o.id, label: o.name })));
  protected readonly tagOptions = computed(() => this.catalog.tags().map((t) => ({ value: t.name, label: t.name })));

  constructor() {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.catalog.loadOrgUnits().catch(() => undefined);
    void this.catalog.loadTags().catch(() => undefined);
    this.connectorsApi.list({}, { silent: true }).then(
      (r) => this.connectors.set(r.items),
      () => this.connectors.set([]),
    );
    effect(() => {
      const f = this.filters();
      untracked(() => {
        this.qText = f.q ?? '';
        void this.load();
      });
    });
  }

  protected update(patch: Partial<ReviewFilters>): void {
    const next = { ...this.filters(), ...patch };
    void this.router.navigate([], {
      relativeTo: this.route,
      queryParams: {
        status: next.status === 'open' ? null : next.status,
        connector: next.connector,
        type: next.type,
        kind: next.kind,
        q: next.q,
      },
    });
  }

  async load(more = false): Promise<void> {
    const seq = ++this.seq;
    this.loading.set(true);
    this.loadError.set(null);
    try {
      const page = await this.api.list(reviewQuery(this.filters(), more ? this.cursor() : null), { silent: true });
      if (seq !== this.seq) return;
      this.items.set(more ? [...this.items(), ...page.items] : page.items);
      this.total.set(page.total);
      this.cursor.set(page.next_cursor);
      if (!more) this.selection.set([]);
    } catch (err) {
      if (seq !== this.seq) return;
      this.items.set([]);
      this.loadError.set(problemMessage(problemOf(err)) || this.i18n.t('errors.loadFailed'));
    } finally {
      if (seq === this.seq) this.loading.set(false);
    }
  }

  protected open(p: ConnectorProposal): void {
    this.detail.set(p);
  }

  protected hasKeys(o: Record<string, unknown> | null | undefined): boolean {
    return !!o && Object.keys(o).length > 0;
  }

  /** Reported values as a diff-view payload (redacted ones marked). */
  protected valuesOf(p: ConnectorProposal): Record<string, unknown> {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(p.values)) {
      out[k] = p.redacted_fields.includes(k) ? { old: null, new: null, redacted: true } : v;
    }
    return out;
  }

  protected statusChoices(typeKey: string): { value: string; label: string }[] {
    const type = this.catalog.type(typeKey);
    return (type?.statuses?.length ? type.statuses : DEFAULT_STATUSES).map((s) => ({ value: s, label: this.i18n.status(s) }));
  }

  protected nameOf(id: string): string {
    return this.bulkNames.get(id) ?? id;
  }

  protected openAccept(p: ConnectorProposal): void {
    const fields = p.kind === 'create' ? (this.catalog.type(p.type_key)?.effective_fields ?? []) : [];
    this.actionError.set(null);
    this.accepting.set({
      proposal: p,
      reason: '',
      name: p.name,
      status: null,
      criticality: null,
      org_unit_id: null,
      owner_id: null,
      location_id: null,
      tags: [],
      fields,
      attributes: fields.length ? buildAttributesForm(fields, p.values, { redacted: p.redacted_fields }) : null,
    });
  }

  /** Overrides of a create proposal: only what the reviewer changed (written as manual values). */
  static overrides(a: AcceptDraft, attributes: Record<string, unknown>): ProposalAccept['overrides'] {
    const o: NonNullable<ProposalAccept['overrides']> = {};
    if (a.name.trim() && a.name.trim() !== a.proposal.name) o.name = a.name.trim();
    if (a.status) o.status = a.status;
    if (a.criticality) o.criticality = a.criticality;
    if (a.org_unit_id) o.org_unit_id = a.org_unit_id;
    if (a.owner_id) o.owner_id = a.owner_id;
    if (a.location_id) o.location_id = a.location_id;
    if (a.tags.length) o.tags = [...a.tags];
    if (Object.keys(attributes).length) o.attributes = attributes;
    return Object.keys(o).length ? o : undefined;
  }

  protected async accept(): Promise<void> {
    const a = this.accepting();
    if (!a) return;
    const body: ProposalAccept = {};
    if (a.proposal.kind === 'create') {
      const attrs = a.attributes ? patchAttributes(a.attributes, a.fields, a.proposal.values) : {};
      const overrides = ReviewQueuePage.overrides(a, attrs);
      if (overrides) body.overrides = overrides;
    }
    if (a.reason.trim()) body.reason = a.reason.trim();
    this.actionBusy.set(true);
    this.actionError.set(null);
    try {
      const res = await this.api.accept(a.proposal.id, body, { silent: true });
      this.toast.add({ severity: 'success', summary: this.i18n.t('connectors.review.accepted', { name: res.asset.name }), life: 4000 });
      this.accepting.set(null);
      this.detail.set(null);
      this.reviewCount.refresh();
      await this.load();
    } catch (err) {
      const p = problemOf(err);
      this.actionError.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.actionBusy.set(false);
    }
  }

  protected openReject(list: ConnectorProposal[]): void {
    this.rejectComment = '';
    this.actionError.set(null);
    this.rejecting.set(list);
  }

  protected async reject(): Promise<void> {
    const list = this.rejecting();
    if (!list?.length) return;
    const comment = this.rejectComment.trim() || null;
    this.actionBusy.set(true);
    this.actionError.set(null);
    try {
      if (list.length === 1) {
        await this.api.reject(list[0].id, comment, { silent: true });
        this.toast.add({ severity: 'success', summary: this.i18n.t('connectors.review.rejected', { name: list[0].name }), life: 4000 });
      } else {
        this.rememberNames(list);
        const res = await this.api.rejectMany(list.map((p) => p.id), comment, { silent: true });
        this.bulkResults.set(res.results);
      }
      this.rejecting.set(null);
      this.detail.set(null);
      this.reviewCount.refresh();
      await this.load();
    } catch (err) {
      const p = problemOf(err);
      this.actionError.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.actionBusy.set(false);
    }
  }

  protected openBulk(action: 'accept' | 'reject'): void {
    const open = this.selection().filter((p) => p.status === 'open');
    if (!open.length) return;
    if (action === 'reject') this.openReject(open);
    else {
      this.bulkReason = '';
      this.bulkAccepting.set(true);
    }
  }

  private rememberNames(list: ConnectorProposal[]): void {
    for (const p of list) this.bulkNames.set(p.id, p.name);
  }

  protected async acceptBulk(): Promise<void> {
    const list = this.selection().filter((p) => p.status === 'open');
    if (!list.length) return;
    this.rememberNames(list);
    this.bulkBusy.set(true);
    try {
      const res = await this.api.acceptMany(list.map((p) => p.id), this.bulkReason.trim() || null, { silent: true });
      this.bulkResults.set(res.results);
      this.bulkAccepting.set(false);
      this.reviewCount.refresh();
      await this.load();
    } catch (err) {
      const p = problemOf(err);
      this.toast.add({ severity: 'error', summary: p?.title || this.i18n.t('errors.generic'), detail: problemMessage(p), life: 8000 });
    } finally {
      this.bulkBusy.set(false);
    }
  }
}
