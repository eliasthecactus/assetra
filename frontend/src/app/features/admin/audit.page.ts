import { Component, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { AdminApi, AuditQuery } from '../../api/admin.api';
import { AuditVerify, ChangeEvent } from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { DiffViewComponent } from './diff-view.component';

export interface AuditFilters {
  entity_type: string;
  action: string;
  actor_id: string;
  asset_id: string;
  severity: string;
  /** `YYYY-MM-DD` (local day) */
  from: string;
  to: string;
}

const FILTER_KEYS: (keyof AuditFilters)[] = ['entity_type', 'action', 'actor_id', 'asset_id', 'severity', 'from', 'to'];

export function emptyAuditFilters(): AuditFilters {
  return { entity_type: '', action: '', actor_id: '', asset_id: '', severity: '', from: '', to: '' };
}

/** Local day boundaries as ISO UTC timestamps (`to` is inclusive). */
export function dayToIso(day: string, end: boolean): string | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return null;
  const d = new Date(`${day}T${end ? '23:59:59.999' : '00:00:00'}`);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

export function auditQuery(f: AuditFilters): AuditQuery {
  return {
    entity_type: f.entity_type.trim() || null,
    action: f.action.trim() || null,
    actor_id: f.actor_id.trim() || null,
    asset_id: f.asset_id.trim() || null,
    severity: f.severity || null,
    from: dayToIso(f.from, false),
    to: dayToIso(f.to, true),
  };
}

/** Audit log with URL-synced filters, cursor paging, hash-chain verification and export. */
@Component({
  selector: 'app-admin-audit-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TableModule,
    TagModule,
    TranslatePipe,
    CanDirective,
    DiffViewComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'admin.audit.title' | t }}</h1></div>
        <div class="actions">
          <ng-container *can="'audit:export'">
            <p-button
              icon="pi pi-shield"
              [label]="'admin.audit.verify' | t"
              severity="secondary"
              [loading]="verifying()"
              (onClick)="verify()"
            />
            <a class="p-button p-button-secondary p-button-outlined" [href]="exportUrl('csv')" download>
              <i class="pi pi-download" aria-hidden="true"></i>&nbsp;{{ 'admin.audit.exportCsv' | t }}
            </a>
            <a class="p-button p-button-secondary p-button-outlined" [href]="exportUrl('json')" download>
              <i class="pi pi-download" aria-hidden="true"></i>&nbsp;{{ 'admin.audit.exportJson' | t }}
            </a>
          </ng-container>
        </div>
      </header>

      @if (verifyResult(); as v) {
        <p-message
          [severity]="v.ok ? 'success' : 'error'"
          [text]="
            v.ok
              ? ('admin.audit.verifyOk' | t: { n: v.checked })
              : ('admin.audit.verifyBad' | t: { n: v.checked, id: v.first_bad_id ?? '?', problem: v.problem ?? '' })
          "
          [closable]="true"
          (onClose)="verifyResult.set(null)"
          data-testid="audit-verify-result"
        />
        @if (v.last_id != null && v.last_hash) {
          <p class="small muted" data-testid="audit-verify-head">
            {{ 'admin.audit.verifyHead' | t: { id: v.last_id, at: v.last_at ? i18n.dateTime(v.last_at) : '?' } }}
            <code [title]="v.last_hash">{{ v.last_hash.slice(0, 16) }}…</code>
          </p>
        }
      }
      @if (verifyError()) {
        <p-message severity="error" [text]="verifyError()!" [closable]="true" (onClose)="verifyError.set(null)" />
      }

      <form class="panel form-grid filters" (ngSubmit)="apply()" role="search" [attr.aria-label]="'admin.audit.filters' | t">
        <div class="field">
          <label for="au-entity">{{ 'admin.audit.entityType' | t }}</label>
          <input id="au-entity" name="entity_type" pInputText [(ngModel)]="draft.entity_type" [fluid]="true" />
        </div>
        <div class="field">
          <label for="au-action">{{ 'admin.audit.action' | t }}</label>
          <input id="au-action" name="action" pInputText [(ngModel)]="draft.action" [fluid]="true" />
        </div>
        <div class="field">
          <label for="au-actor">{{ 'admin.audit.actorId' | t }}</label>
          <input id="au-actor" name="actor_id" pInputText class="mono" [(ngModel)]="draft.actor_id" [fluid]="true" />
        </div>
        <div class="field">
          <label for="au-asset">{{ 'admin.audit.assetId' | t }}</label>
          <input id="au-asset" name="asset_id" pInputText class="mono" [(ngModel)]="draft.asset_id" [fluid]="true" />
        </div>
        <div class="field">
          <label for="au-severity">{{ 'admin.audit.severity' | t }}</label>
          <p-select
            inputId="au-severity"
            name="severity"
            [options]="severityOptions()"
            optionLabel="label"
            optionValue="value"
            [(ngModel)]="draft.severity"
            [showClear]="true"
            [placeholder]="'common.any' | t"
            [fluid]="true"
          />
        </div>
        <div class="field">
          <label for="au-from">{{ 'common.from' | t }}</label>
          <input id="au-from" name="from" type="date" pInputText [(ngModel)]="draft.from" [fluid]="true" />
        </div>
        <div class="field">
          <label for="au-to">{{ 'common.to' | t }}</label>
          <input id="au-to" name="to" type="date" pInputText [(ngModel)]="draft.to" [fluid]="true" />
        </div>
        <div class="form-actions field">
          <p-button type="button" [label]="'common.reset' | t" severity="secondary" [text]="true" (onClick)="clear()" />
          <p-button type="submit" icon="pi pi-filter" [label]="'common.apply' | t" />
        </div>
      </form>

      <p-table
        [value]="events()"
        [loading]="loading()"
        styleClass="dense"
        dataKey="id"
        [expandedRowKeys]="expanded()"
      >
        <ng-template #header>
          <tr>
            <th scope="col"><span class="sr-only">{{ 'admin.audit.details' | t }}</span></th>
            <th scope="col">{{ 'admin.audit.at' | t }}</th>
            <th scope="col">{{ 'admin.audit.actor' | t }}</th>
            <th scope="col">{{ 'admin.audit.source' | t }}</th>
            <th scope="col">{{ 'admin.audit.action' | t }}</th>
            <th scope="col">{{ 'admin.audit.entity' | t }}</th>
            <th scope="col">{{ 'common.reason' | t }}</th>
          </tr>
        </ng-template>
        <ng-template #body let-e let-open="expanded">
          <tr>
            <td>
              <p-button
                [icon]="open ? 'pi pi-chevron-down' : 'pi pi-chevron-right'"
                [text]="true"
                size="small"
                [ariaLabel]="(open ? 'admin.audit.hideDiff' : 'admin.audit.showDiff') | t: { id: e.id }"
                [attr.aria-expanded]="open"
                (onClick)="toggle(e)"
              />
            </td>
            <td class="nowrap small">{{ i18n.dateTime(e.at) }}</td>
            <td>
              @if (e.actor_id) {
                <a [routerLink]="[]" [queryParams]="{ actor_id: e.actor_id }" queryParamsHandling="merge">{{ e.actor_name }}</a>
              } @else {
                {{ e.actor_name }}
              }
            </td>
            <td><span class="mono small">{{ e.source }}</span></td>
            <td>
              <span class="mono small">{{ e.action }}</span>
              @if (e.severity === 'high') {
                <p-tag severity="danger" [value]="'admin.audit.high' | t" />
              }
            </td>
            <td class="small">
              {{ e.entity_type }}
              @if (e.asset_id) {
                <a [routerLink]="['/assets', e.asset_id]" class="mono">{{ e.asset_id }}</a>
              } @else if (e.entity_id) {
                <span class="mono">{{ e.entity_id }}</span>
              }
            </td>
            <td class="small">{{ e.reason }}</td>
          </tr>
        </ng-template>
        <ng-template #expandedrow let-e>
          <tr>
            <td></td>
            <td colspan="6">
              <app-diff-view [diff]="e.diff" />
              <span class="muted small">#{{ e.id }}</span>
            </td>
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr><td colspan="7" class="empty">{{ 'admin.audit.empty' | t }}</td></tr>
        </ng-template>
      </p-table>
      <div class="row">
        <span class="muted small">{{ 'admin.audit.shown' | t: { n: events().length, total: total() } }}</span>
        <span class="spacer"></span>
        @if (nextCursor()) {
          <p-button [label]="'common.loadMore' | t" severity="secondary" [loading]="loading()" (onClick)="more()" />
        }
      </div>
    </section>
  `,
  styles: `
    .filters {
      grid-template-columns: repeat(auto-fill, minmax(12rem, 1fr));
    }
    .form-actions.field {
      flex-direction: row;
      align-self: end;
    }
  `,
})
export class AuditPage {
  private readonly admin = inject(AdminApi);
  protected readonly i18n = inject(I18n);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);

  protected readonly filters = signal<AuditFilters>(emptyAuditFilters());
  protected draft: AuditFilters = emptyAuditFilters();
  protected readonly events = signal<ChangeEvent[]>([]);
  protected readonly total = signal(0);
  protected readonly nextCursor = signal<string | null>(null);
  protected readonly loading = signal(false);
  protected readonly expanded = signal<Record<string, boolean>>({});
  protected readonly verifying = signal(false);
  protected readonly verifyResult = signal<AuditVerify | null>(null);
  protected readonly verifyError = signal<string | null>(null);
  private seq = 0;

  protected readonly severityOptions = computed(() => {
    this.i18n.lang();
    return [
      { value: 'info', label: this.i18n.t('admin.audit.info') },
      { value: 'high', label: this.i18n.t('admin.audit.high') },
    ];
  });

  constructor() {
    this.route.queryParamMap.pipe(takeUntilDestroyed()).subscribe((params) => {
      const f = emptyAuditFilters();
      for (const key of FILTER_KEYS) f[key] = params.get(key) ?? '';
      this.filters.set(f);
      this.draft = { ...f };
      void this.load(false);
    });
  }

  private async load(append: boolean): Promise<void> {
    const seq = ++this.seq;
    this.loading.set(true);
    try {
      const page = await this.admin.audit({
        ...auditQuery(this.filters()),
        cursor: append ? this.nextCursor() : null,
        limit: 100,
      });
      if (seq !== this.seq) return;
      this.events.update((list) => (append ? [...list, ...page.items] : page.items));
      this.total.set(page.total);
      this.nextCursor.set(page.next_cursor);
      if (!append) this.expanded.set({});
    } catch {
      if (seq === this.seq && !append) this.events.set([]);
    } finally {
      if (seq === this.seq) this.loading.set(false);
    }
  }

  protected apply(): void {
    const queryParams: Record<string, string | null> = {};
    for (const key of FILTER_KEYS) queryParams[key] = this.draft[key]?.trim() || null;
    void this.router.navigate([], { relativeTo: this.route, queryParams });
  }

  protected clear(): void {
    this.draft = emptyAuditFilters();
    this.apply();
  }

  protected more(): void {
    void this.load(true);
  }

  protected toggle(e: ChangeEvent): void {
    this.expanded.update((x) => {
      const next = { ...x };
      if (next[e.id]) delete next[e.id];
      else next[e.id] = true;
      return next;
    });
  }

  protected exportUrl(format: 'csv' | 'json'): string {
    const q = auditQuery(this.filters());
    return this.admin.auditExportUrl(format, q.from, q.to);
  }

  protected async verify(): Promise<void> {
    this.verifying.set(true);
    this.verifyResult.set(null);
    this.verifyError.set(null);
    try {
      this.verifyResult.set(await this.admin.verifyAudit({ silent: true }));
    } catch (err) {
      const p = problemOf(err);
      this.verifyError.set(problemMessage(p) || p?.title || this.i18n.t('errors.generic'));
    } finally {
      this.verifying.set(false);
    }
  }
}
