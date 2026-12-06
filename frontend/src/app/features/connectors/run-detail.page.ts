import { Component, computed, effect, inject, input, OnDestroy, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { ConnectorsApi } from '../../api/connectors.api';
import { ConnectorRun, ConnectorRunStatus, LogLevel, RUN_ITEM_ACTIONS, RunItem, RunItemAction, RunLogLine } from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { Catalog } from '../../core/catalog.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { DiffViewComponent } from '../admin/diff-view.component';
import { formatDuration, RunCountsComponent, RunStatusComponent, Severity } from './run-ui';

const ACTIVE: ConnectorRunStatus[] = ['queued', 'running'];
const PAGE = 100;

export function actionSeverity(action: RunItemAction): Severity {
  switch (action) {
    case 'create':
    case 'relation_create':
    case 'unstale':
      return 'success';
    case 'update':
    case 'link':
      return 'info';
    case 'error':
      return 'danger';
    case 'stale':
    case 'relation_remove':
    case 'propose_create':
    case 'propose_link':
      return 'warn';
    default:
      return 'secondary';
  }
}

/** `/connectors/:id/runs/:runId`: run header, counts, stale phase, failed scopes, items (planned changes of a dry run) and log. */
@Component({
  selector: 'app-run-detail-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    MessageModule,
    MultiSelectModule,
    SelectModule,
    TableModule,
    TagModule,
    CanDirective,
    TranslatePipe,
    DiffViewComponent,
    RunCountsComponent,
    RunStatusComponent,
  ],
  template: `
    <section class="page">
      <nav class="small" [attr.aria-label]="'connectors.breadcrumb' | t">
        <a routerLink="/connectors">{{ 'connectors.title' | t }}</a>
        <span aria-hidden="true"> / </span>
        <a [routerLink]="['/connectors', id()]">{{ run()?.connector_name ?? id() }}</a>
        <span aria-hidden="true"> / </span>
        <a [routerLink]="['/connectors', id()]" [queryParams]="{ tab: 'runs' }">{{ 'connectors.tabs.runs' | t }}</a>
      </nav>
      @if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      } @else if (run(); as r) {
        <header class="page-header">
          <div class="title">
            <h1>{{ (r.dry_run ? 'runs.dryRunTitle' : 'runs.title') | t }}</h1>
            <app-run-status [status]="r.status" [dryRun]="r.dry_run" [partial]="r.partial" />
          </div>
          <div class="actions">
            @if (active()) {
              <p-button *can="'connectors:run'" [label]="'connectors.cancelRun' | t" icon="pi pi-stop" severity="danger" [outlined]="true" (onClick)="cancel()" data-testid="run-cancel" />
            }
          </div>
        </header>
        @if (r.dry_run) {
          <p-message severity="info" icon="pi pi-eye" data-testid="dry-run-banner">{{ 'runs.dryRunBanner' | t }}</p-message>
        }
        @if (r.error) {
          <p-message severity="error" data-testid="run-error"><span class="pre">{{ r.error }}</span></p-message>
        }
        <div class="grid">
          <section class="panel">
            <dl class="kv">
              <dt>{{ 'runs.trigger' | t }}</dt>
              <dd>
                {{ 'runs.triggers.' + r.trigger | t }}
                @if (r.triggered_by) {
                  <span class="muted">· {{ r.triggered_by.display_name }}</span>
                }
              </dd>
              <dt>{{ 'runs.queued' | t }}</dt>
              <dd>{{ i18n.dateTime(r.queued_at) }}</dd>
              <dt>{{ 'runs.started' | t }}</dt>
              <dd>{{ r.started_at ? i18n.dateTime(r.started_at) : '–' }}</dd>
              <dt>{{ 'runs.finished' | t }}</dt>
              <dd>{{ r.finished_at ? i18n.dateTime(r.finished_at) : '–' }}</dd>
              <dt>{{ 'runs.duration' | t }}</dt>
              <dd>{{ duration(r.duration_ms) || '–' }}</dd>
              @if (r.scope) {
                <dt>{{ 'runs.scope' | t }}</dt>
                <dd>{{ 'runs.scopeAssets' | t: { n: r.scope.asset_ids.length } }}</dd>
              }
              @if (r.stale_phase) {
                <dt>{{ 'runs.stalePhase' | t }}</dt>
                <dd data-testid="stale-phase">{{ 'runs.stalePhases.' + r.stale_phase | t }}</dd>
              }
              <dt>ID</dt>
              <dd class="mono small">{{ r.id }}</dd>
            </dl>
          </section>
          <section class="panel">
            <h2 class="panel-title">{{ 'runs.countsTitle' | t }}</h2>
            <app-run-counts [counts]="r.counts" [full]="true" />
          </section>
        </div>

        @if (r.failed_scopes.length) {
          <section class="panel" data-testid="failed-scopes">
            <h2 class="panel-title">{{ 'runs.failedScopes' | t }}</h2>
            <p class="muted small">{{ 'runs.failedScopesHelp' | t }}</p>
            <ul class="scopes">
              @for (s of r.failed_scopes; track s.key) {
                <li><code class="mono">{{ s.key }}</code>: {{ s.message }}</li>
              }
            </ul>
          </section>
        }

        <section class="panel">
          <h2 class="panel-title">{{ (r.dry_run ? 'runs.plannedChanges' : 'runs.items') | t }} <span class="muted small">({{ r.items_total }})</span></h2>
          @if (r.items_truncated) {
            <p-message severity="warn" [text]="'runs.itemsTruncated' | t" />
          }
          <div class="row filters">
            <p-multiselect
              [options]="actionOptions()"
              optionLabel="label"
              optionValue="value"
              [ngModel]="actions()"
              (ngModelChange)="actions.set($event ?? []); loadItems()"
              [placeholder]="'runs.allActions' | t"
              [ariaLabel]="'runs.action' | t"
              display="chip"
              data-testid="item-action-filter"
            />
          </div>
          <p-table [value]="items()" [loading]="itemsLoading()" styleClass="dense" data-testid="run-items">
            <ng-template #header>
              <tr>
                <th scope="col">{{ 'runs.action' | t }}</th>
                <th scope="col">{{ 'common.name' | t }}</th>
                <th scope="col">{{ 'common.type' | t }}</th>
                <th scope="col">{{ 'connectors.externalId' | t }}</th>
                <th scope="col">{{ 'runs.changes' | t }}</th>
              </tr>
            </ng-template>
            <ng-template #body let-it>
              <tr [attr.data-action]="it.action">
                <td><p-tag [severity]="severity(it.action)" [value]="'runs.actions.' + it.action | t" /></td>
                <td>
                  @if (it.asset) {
                    <a [routerLink]="['/assets', it.asset.id]">{{ it.name }}</a>
                  } @else {
                    {{ it.name }}
                  }
                </td>
                <td>{{ catalog.typeName(it.type_key) }}</td>
                <td class="mono small">{{ it.external_id ?? '–' }}</td>
                <td>
                  @if (it.relation; as rel) {
                    <span class="small">
                      {{ rel.from.name }} <span class="muted">—{{ rel.type_key }}→</span> {{ rel.to.name }}
                    </span>
                  }
                  <app-diff-view [diff]="it.changes" />
                  @if (it.message) {
                    <div class="small" [class.error-text]="it.action === 'error'">{{ it.message }}</div>
                  }
                </td>
              </tr>
            </ng-template>
            <ng-template #emptymessage>
              <tr>
                <td colspan="5" class="empty">{{ (active() ? 'runs.inProgress' : 'runs.noItems') | t }}</td>
              </tr>
            </ng-template>
          </p-table>
          @if (itemsCursor()) {
            <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="loadItems(true)" />
          }
        </section>

        <section class="panel">
          <h2 class="panel-title">{{ 'runs.log' | t }} <span class="muted small">({{ r.log_total }})</span></h2>
          @if (r.log_truncated) {
            <p-message severity="warn" [text]="'runs.logTruncated' | t" />
          }
          <div class="row filters">
            <label for="log-level" class="small">{{ 'runs.logLevel' | t }}</label>
            <p-select inputId="log-level" [options]="levelOptions()" optionLabel="label" optionValue="value" [ngModel]="level()" (ngModelChange)="level.set($event); loadLog()" size="small" />
          </div>
          <ol class="log mono" data-testid="run-log">
            @for (l of log(); track l.seq) {
              <li [class]="'lvl-' + l.level">
                <span class="muted">{{ time(l.at) }}</span>
                <span class="lvl">{{ l.level }}</span>
                <span class="msg">{{ l.message }}</span>
                @if (l.external_id) {
                  <span class="muted">({{ l.external_id }})</span>
                }
              </li>
            } @empty {
              <li class="muted">{{ 'runs.noLog' | t }}</li>
            }
          </ol>
          @if (logCursor()) {
            <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="loadLog(true)" />
          }
        </section>
      } @else {
        <p class="muted">{{ 'common.loading' | t }}</p>
      }
    </section>
  `,
  styles: `
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(22rem, 1fr));
      gap: 1rem;
      align-items: start;
    }
    .filters {
      margin-bottom: 0.5rem;
    }
    .pre {
      white-space: pre-line;
    }
    .scopes {
      margin: 0;
      padding-left: 1.2rem;
    }
    .log {
      list-style: none;
      margin: 0;
      padding: 0.5rem;
      max-height: 28rem;
      overflow: auto;
      background: var(--p-content-hover-background);
      border-radius: var(--app-radius);
      font-size: 0.8rem;
      word-break: normal;
      li {
        display: flex;
        gap: 0.5rem;
        padding: 0.05rem 0;
      }
      .lvl {
        width: 4.5rem;
        flex: none;
        text-transform: uppercase;
      }
      .msg {
        flex: 1 1 auto;
        overflow-wrap: anywhere;
      }
      .lvl-warning .lvl {
        color: var(--p-orange-600);
      }
      .lvl-error .lvl,
      .lvl-error .msg {
        color: var(--p-red-600);
      }
    }
  `,
})
export class RunDetailPage implements OnDestroy {
  private readonly api = inject(ConnectorsApi);
  private readonly toast = inject(MessageService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);

  readonly id = input.required<string>();
  readonly runId = input.required<string>();

  protected readonly run = signal<ConnectorRun | null>(null);
  protected readonly loadError = signal<string | null>(null);
  protected readonly items = signal<RunItem[]>([]);
  protected readonly itemsLoading = signal(false);
  protected readonly itemsCursor = signal<string | null>(null);
  protected readonly actions = signal<RunItemAction[]>([]);
  protected readonly log = signal<RunLogLine[]>([]);
  protected readonly logCursor = signal<string | null>(null);
  protected readonly level = signal<LogLevel>('info');
  protected readonly active = computed(() => ACTIVE.includes(this.run()?.status ?? 'succeeded'));
  private poll: ReturnType<typeof setTimeout> | undefined;

  protected readonly actionOptions = computed(() => {
    this.i18n.lang();
    return RUN_ITEM_ACTIONS.map((a) => ({ value: a, label: this.i18n.t(`runs.actions.${a}`) }));
  });
  protected readonly levelOptions = computed(() => {
    this.i18n.lang();
    return (['debug', 'info', 'warning', 'error'] as LogLevel[]).map((l) => ({ value: l, label: this.i18n.t(`runs.levels.${l}`) }));
  });

  constructor() {
    void this.catalog.loadTypes().catch(() => undefined);
    effect(() => {
      const runId = this.runId();
      untracked(() => void this.load(runId));
    });
  }

  ngOnDestroy(): void {
    clearTimeout(this.poll);
  }

  private async load(runId: string): Promise<void> {
    clearTimeout(this.poll);
    try {
      const run = await this.api.getRun(runId, { silent: true });
      const wasActive = this.active();
      this.run.set(run);
      this.loadError.set(null);
      if (ACTIVE.includes(run.status)) {
        this.poll = setTimeout(() => void this.load(runId), 2000);
      }
      // Items and log: first load, and once more when the run has just finished.
      if (!this.items().length || wasActive || ACTIVE.includes(run.status)) {
        void this.loadItems();
        void this.loadLog();
      }
    } catch (err) {
      const p = problemOf(err);
      this.loadError.set(p?.status === 404 ? this.i18n.t('runs.notFound') : problemMessage(p) || this.i18n.t('errors.loadFailed'));
    }
  }

  protected async loadItems(more = false): Promise<void> {
    this.itemsLoading.set(true);
    try {
      const page = await this.api.runItems(this.runId(), {
        action: this.actions().length ? this.actions() : null,
        limit: PAGE,
        cursor: more ? this.itemsCursor() : null,
      }, { silent: true });
      this.items.set(more ? [...this.items(), ...page.items] : page.items);
      this.itemsCursor.set(page.next_cursor);
    } catch {
      if (!more) this.items.set([]);
    } finally {
      this.itemsLoading.set(false);
    }
  }

  protected async loadLog(more = false): Promise<void> {
    try {
      const page = await this.api.runLog(this.runId(), { level: this.level(), limit: 200, cursor: more ? this.logCursor() : null }, { silent: true });
      this.log.set(more ? [...this.log(), ...page.items] : page.items);
      this.logCursor.set(page.next_cursor);
    } catch {
      if (!more) this.log.set([]);
    }
  }

  protected async cancel(): Promise<void> {
    try {
      this.run.set(await this.api.cancelRun(this.runId()));
      this.toast.add({ severity: 'info', summary: this.i18n.t('connectors.cancelRequested'), life: 3000 });
    } catch {
      // Shown by the global handler.
    }
    await this.load(this.runId());
  }

  protected severity(action: RunItemAction): Severity {
    return actionSeverity(action);
  }

  protected duration(ms: number | null): string {
    return formatDuration(ms);
  }

  protected time(iso: string): string {
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? iso : d.toLocaleTimeString(this.i18n.lang() === 'de' ? 'de-CH' : 'en-GB');
  }
}
