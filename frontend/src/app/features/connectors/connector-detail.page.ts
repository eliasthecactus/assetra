import { Component, computed, effect, inject, input, OnDestroy, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TabsModule } from 'primeng/tabs';
import { TagModule } from 'primeng/tag';
import { ConnectorsApi } from '../../api/connectors.api';
import {
  CONNECTOR_RUN_STATUSES,
  ConnectorInstance,
  ConnectorKind,
  ConnectorLink,
  ConnectorRun,
  ConnectorRunStatus,
  ConnectorRunSummary,
  ConnectorTarget,
  TestResult,
} from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { Catalog } from '../../core/catalog.service';
import { ConfigStatusService } from '../../core/config-status.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { ManagedBadgeComponent } from '../../ui/config/managed-badge.component';
import { ConnectorFormComponent } from './connector-form.component';
import { ContextListComponent } from './context-list.component';
import { startRun } from './run-actions';
import { formatDuration, RunCountsComponent, RunStatusComponent } from './run-ui';
import { RunnerWarningComponent } from './runner-warning.component';

export type ConnectorTab = 'overview' | 'runs' | 'objects' | 'settings';
const TABS: ConnectorTab[] = ['overview', 'runs', 'objects', 'settings'];
const ACTIVE: ConnectorRunStatus[] = ['queued', 'running'];
const PAGE = 50;

/** `/connectors/:id`: overview, runs, linked objects and settings of a connector instance. */
@Component({
  selector: 'app-connector-detail-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    InputTextModule,
    MessageModule,
    SelectModule,
    TableModule,
    TabsModule,
    TagModule,
    CanDirective,
    TranslatePipe,
    ManagedBadgeComponent,
    ConnectorFormComponent,
    ContextListComponent,
    RunCountsComponent,
    RunStatusComponent,
    RunnerWarningComponent,
  ],
  template: `
    <section class="page">
      <nav class="small" [attr.aria-label]="'connectors.breadcrumb' | t">
        <a routerLink="/connectors">{{ 'connectors.title' | t }}</a>
      </nav>
      @if (notFound()) {
        <div class="empty">
          <h1>{{ 'connectors.notFound' | t }}</h1>
          <a routerLink="/connectors">{{ 'connectors.backToList' | t }}</a>
        </div>
      } @else if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      } @else if (instance(); as c) {
        <header class="page-header">
          <div class="title">
            <h1 data-testid="connector-title">{{ c.name }}</h1>
            <app-managed-badge kind="connectors" [key]="c.id" />
            <p-tag severity="secondary" [value]="c.kind_name" />
            <p-tag [severity]="c.mode === 'propose' ? 'info' : 'secondary'" [value]="'connectors.mode.' + c.mode | t" />
            <p-tag [severity]="c.enabled ? 'success' : 'secondary'" [value]="(c.enabled ? 'common.enabled' : 'common.disabled') | t" data-testid="connector-enabled" />
            @if (!c.kind_available) {
              <p-tag severity="warn" [value]="'connectors.unavailable' | t" />
            }
          </div>
          <div class="actions">
            <ng-container *can="'connectors:run'">
              @if (c.active_run; as r) {
                <p-button [label]="'connectors.cancelRun' | t" icon="pi pi-stop" severity="danger" [outlined]="true" [loading]="busy()" (onClick)="cancel(r.id)" data-testid="connector-cancel" />
              } @else {
                <p-button [label]="'connectors.runNow' | t" icon="pi pi-play" [loading]="busy()" [disabled]="!c.enabled || !c.kind_available" (onClick)="run(false)" data-testid="connector-run" />
                <p-button [label]="'connectors.dryRun' | t" icon="pi pi-eye" severity="secondary" [outlined]="true" [disabled]="busy() || !c.kind_available" (onClick)="run(true)" data-testid="connector-dry-run" />
              }
            </ng-container>
            @if (kind()?.supports_test) {
              <p-button *can="'connectors:manage'" [label]="'connectors.test.action' | t" icon="pi pi-bolt" severity="secondary" [text]="true" [loading]="testing()" [disabled]="!c.kind_available" (onClick)="test()" data-testid="connector-test-stored" />
            }
          </div>
        </header>
        @if (c.description) {
          <p class="muted">{{ c.description }}</p>
        }
        <app-runner-warning />
        @if (testResult(); as r) {
          <p-message [severity]="r.ok ? 'success' : 'error'" data-testid="connector-test-result">
            <span>{{ r.message }} ({{ r.duration_ms }} ms)</span>
            @for (d of r.details; track $index) {
              <span class="small"> · {{ d.label }}: {{ d.value }}</span>
            }
          </p-message>
        }

        <p-tabs [value]="activeTab()" (valueChange)="selectTab($event)">
          <p-tablist>
            <p-tab value="overview" data-testid="tab-overview">{{ 'connectors.tabs.overview' | t }}</p-tab>
            <p-tab value="runs" data-testid="tab-runs">{{ 'connectors.tabs.runs' | t }}</p-tab>
            <p-tab value="objects" data-testid="tab-objects">{{ 'connectors.tabs.objects' | t }} ({{ c.stats.links }})</p-tab>
            @if (canManage()) {
              <p-tab value="settings" data-testid="tab-settings">{{ 'connectors.tabs.settings' | t }}</p-tab>
            }
          </p-tablist>
          <p-tabpanels>
            <p-tabpanel value="overview">
              <div class="grid">
                <section class="panel">
                  <h2 class="panel-title">{{ 'connectors.status' | t }}</h2>
                  <dl class="kv">
                    @if (activeRun(); as r) {
                      <dt>{{ 'connectors.activeRun' | t }}</dt>
                      <dd data-testid="active-run">
                        <a [routerLink]="['/connectors', c.id, 'runs', r.id]"><app-run-status [status]="r.status" [dryRun]="r.dry_run" [partial]="r.partial" /></a>
                        <div><app-run-counts [counts]="r.counts" /></div>
                      </dd>
                    }
                    <dt>{{ 'connectors.lastRun' | t }}</dt>
                    <dd data-testid="last-run">
                      @if (c.last_run; as r) {
                        <a [routerLink]="['/connectors', c.id, 'runs', r.id]"><app-run-status [status]="r.status" [dryRun]="r.dry_run" [partial]="r.partial" /></a>
                        <span class="muted small"> {{ i18n.dateTime(r.finished_at ?? r.queued_at) }}</span>
                        <div><app-run-counts [counts]="r.counts" /></div>
                      } @else {
                        <span class="muted">{{ 'connectors.neverRun' | t }}</span>
                      }
                    </dd>
                    <dt>{{ 'connectors.lastSuccess' | t }}</dt>
                    <dd>{{ c.last_success_at ? i18n.dateTime(c.last_success_at) : ('common.never' | t) }}</dd>
                    <dt>{{ 'connectors.schedule' | t }}</dt>
                    <dd>
                      @if (c.schedule) {
                        <code class="mono">{{ c.schedule }}</code> <span class="muted small">({{ c.timezone }})</span>
                      } @else {
                        {{ 'schedule.summary.manual' | t }}
                      }
                    </dd>
                    <dt>{{ 'connectors.nextRunLabel' | t }}</dt>
                    <dd>{{ c.next_run_at ? i18n.dateTime(c.next_run_at) : '–' }}</dd>
                    <dt>{{ 'connectors.links' | t }}</dt>
                    <dd>{{ c.stats.links }}</dd>
                    <dt>{{ 'connectors.stale' | t }}</dt>
                    <dd>
                      @if (c.stats.stale) {
                        <a [routerLink]="[]" [queryParams]="{ tab: 'objects', stale: 'true' }">{{ c.stats.stale }}</a>
                      } @else {
                        0
                      }
                      @if (c.stale_after_runs === null) {
                        <span class="muted small"> · {{ 'connectors.staleDisabled' | t }}</span>
                      } @else {
                        <span class="muted small"> · {{ 'connectors.staleAfterN' | t: { n: c.stale_after_runs } }}</span>
                      }
                    </dd>
                    <dt>{{ 'connectors.review.open' | t }}</dt>
                    <dd>
                      <a [routerLink]="['/connectors/review']" [queryParams]="{ connector: c.id }">{{ c.stats.open_proposals }}</a>
                    </dd>
                  </dl>
                </section>
                @if (kind(); as k) {
                  <section class="panel">
                    <h2 class="panel-title">{{ 'connectors.writesTitle' | t }}</h2>
                    @for (t of k.targets; track t.type_key) {
                      <div class="target" [attr.data-target]="t.type_key">
                        <strong>{{ t.type_name }}</strong> <span class="muted mono small">({{ t.type_key }})</span>
                        <dl class="kv small">
                          <dt>{{ 'connectors.fields' | t }}</dt>
                          <dd class="mono">{{ t.fields.join(', ') }}</dd>
                          @if (t.create_only.length) {
                            <dt>{{ 'connectors.createOnly' | t }}</dt>
                            <dd class="mono">{{ t.create_only.join(', ') }}</dd>
                          }
                          @if (t.relations.length) {
                            <dt>{{ 'connectors.relations' | t }}</dt>
                            <dd class="mono">{{ t.relations.join(', ') }}</dd>
                          }
                          <dt>{{ 'connectors.match.title' | t }}</dt>
                          <dd class="mono">
                            @for (rule of rulesFor(c, t); track $index; let last = $last) {
                              [{{ rule.join(' + ') }}]{{ last ? '' : ' → ' }}
                            } @empty {
                              {{ 'connectors.match.linkOnly' | t }}
                            }
                          </dd>
                        </dl>
                      </div>
                    }
                  </section>
                }
                <section class="panel">
                  <h2 class="panel-title">{{ 'connectors.outbound.title' | t }}</h2>
                  <p class="muted small">{{ 'connectors.outbound.help' | t }}</p>
                  <dl class="kv small" data-testid="outbound">
                    @if (c.outbound.endpoints.length) {
                      <dt>{{ 'connectors.outbound.endpoints' | t }}</dt>
                      <dd class="mono">{{ c.outbound.endpoints.join(', ') }}</dd>
                    }
                    @if (c.outbound.hosts.length) {
                      <dt>{{ 'connectors.outbound.hosts' | t }}</dt>
                      <dd class="mono">{{ c.outbound.hosts.join(', ') }}</dd>
                    }
                    @if (c.outbound.dns_servers.length) {
                      <dt>{{ 'connectors.outbound.dns' | t }}</dt>
                      <dd class="mono">{{ c.outbound.dns_servers.join(', ') }}</dd>
                    }
                    @if (c.outbound.dynamic) {
                      <dt>{{ 'connectors.outbound.dynamic' | t }}</dt>
                      <dd>{{ c.outbound.dynamic }}</dd>
                    }
                  </dl>
                  @if (!c.outbound.endpoints.length && !c.outbound.hosts.length && !c.outbound.dns_servers.length && !c.outbound.dynamic) {
                    <p class="muted small">{{ 'connectors.outbound.none' | t }}</p>
                  }
                </section>
              </div>
            </p-tabpanel>

            <p-tabpanel value="runs">
              @if (activeTab() === 'runs') {
                <div class="row filters">
                  <p-select
                    [options]="statusOptions()"
                    optionLabel="label"
                    optionValue="value"
                    [ngModel]="runStatus()"
                    (ngModelChange)="runStatus.set($event ?? null); loadRuns()"
                    [showClear]="true"
                    [placeholder]="'connectors.allStatuses' | t"
                    [ariaLabel]="'common.status' | t"
                  />
                  <p-select
                    [options]="dryOptions()"
                    optionLabel="label"
                    optionValue="value"
                    [ngModel]="runDry()"
                    (ngModelChange)="runDry.set($event ?? null); loadRuns()"
                    [showClear]="true"
                    [placeholder]="'connectors.allRuns' | t"
                    [ariaLabel]="'runs.dryRun' | t"
                  />
                  <p-button icon="pi pi-refresh" [text]="true" [ariaLabel]="'common.refresh' | t" (onClick)="loadRuns()" />
                </div>
                <p-table [value]="runs()" [loading]="runsLoading()" dataKey="id" styleClass="dense" data-testid="run-table">
                  <ng-template #header>
                    <tr>
                      <th scope="col">{{ 'common.status' | t }}</th>
                      <th scope="col">{{ 'runs.trigger' | t }}</th>
                      <th scope="col">{{ 'runs.started' | t }}</th>
                      <th scope="col">{{ 'runs.duration' | t }}</th>
                      <th scope="col">{{ 'runs.countsTitle' | t }}</th>
                      <th scope="col"><span class="sr-only">{{ 'common.details' | t }}</span></th>
                    </tr>
                  </ng-template>
                  <ng-template #body let-r>
                    <tr [attr.data-run]="r.id">
                      <td><app-run-status [status]="r.status" [dryRun]="r.dry_run" [partial]="r.partial" /></td>
                      <td>
                        {{ 'runs.triggers.' + r.trigger | t }}
                        @if (r.triggered_by) {
                          <span class="muted small">· {{ r.triggered_by.display_name }}</span>
                        }
                      </td>
                      <td class="nowrap">{{ i18n.dateTime(r.started_at ?? r.queued_at) }}</td>
                      <td class="nowrap">{{ duration(r.duration_ms) }}</td>
                      <td><app-run-counts [counts]="r.counts" /></td>
                      <td><a [routerLink]="['/connectors', c.id, 'runs', r.id]" data-testid="run-link">{{ 'common.details' | t }}</a></td>
                    </tr>
                  </ng-template>
                  <ng-template #emptymessage>
                    <tr>
                      <td colspan="6" class="empty">{{ 'connectors.noRuns' | t }}</td>
                    </tr>
                  </ng-template>
                </p-table>
                @if (runsCursor()) {
                  <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="loadRuns(true)" />
                }
              }
            </p-tabpanel>

            <p-tabpanel value="objects">
              @if (activeTab() === 'objects') {
                <div class="row filters">
                  <input pInputText type="search" [placeholder]="'connectors.objectsSearch' | t" [attr.aria-label]="'common.search' | t" [(ngModel)]="linkQ" (keydown.enter)="loadLinks()" />
                  @if ((kind()?.targets?.length ?? 0) > 1) {
                    <p-select
                      [options]="typeOptions()"
                      optionLabel="label"
                      optionValue="value"
                      [ngModel]="linkType()"
                      (ngModelChange)="linkType.set($event ?? null); loadLinks()"
                      [showClear]="true"
                      [placeholder]="'assets.allTypes' | t"
                      [ariaLabel]="'common.type' | t"
                    />
                  }
                  <p-select
                    [options]="staleOptions()"
                    optionLabel="label"
                    optionValue="value"
                    [ngModel]="linkStale()"
                    (ngModelChange)="setLinkStale($event)"
                    [showClear]="true"
                    [placeholder]="'common.any' | t"
                    [ariaLabel]="'connectors.stale' | t"
                    data-testid="links-stale-filter"
                  />
                  <p-button icon="pi pi-search" [outlined]="true" [ariaLabel]="'common.search' | t" (onClick)="loadLinks()" />
                </div>
                <p-table [value]="links()" [loading]="linksLoading()" styleClass="dense" data-testid="link-table">
                  <ng-template #header>
                    <tr>
                      <th scope="col">{{ 'connectors.asset' | t }}</th>
                      <th scope="col">{{ 'common.type' | t }}</th>
                      <th scope="col">{{ 'connectors.externalId' | t }}</th>
                      <th scope="col">{{ 'connectors.lastSeen' | t }}</th>
                      <th scope="col">{{ 'connectors.missedRuns' | t }}</th>
                      <th scope="col">{{ 'connectors.context' | t }}</th>
                    </tr>
                  </ng-template>
                  <ng-template #body let-l>
                    <tr>
                      <td>
                        <a [routerLink]="['/assets', l.asset.id]">{{ l.asset.name }}</a>
                        @if (l.asset.deleted) {
                          <p-tag severity="danger" [value]="'assets.deletedTag' | t" />
                        }
                        @if (l.stale) {
                          <p-tag severity="warn" [value]="'assets.stale.badge' | t" [title]="l.stale_since ? ('assets.stale.since' | t: { at: i18n.dateTime(l.stale_since) }) : ''" />
                        }
                      </td>
                      <td>{{ catalog.typeName(l.type_key) }}</td>
                      <td class="mono small">{{ l.external_id }}</td>
                      <td class="nowrap">{{ i18n.dateTime(l.last_seen_at) }}</td>
                      <td>{{ l.missed_runs }}</td>
                      <td><app-context-list [context]="l.context" /></td>
                    </tr>
                  </ng-template>
                  <ng-template #emptymessage>
                    <tr>
                      <td colspan="6" class="empty">{{ 'connectors.noLinks' | t }}</td>
                    </tr>
                  </ng-template>
                </p-table>
                @if (linksCursor()) {
                  <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="loadLinks(true)" />
                }
              }
            </p-tabpanel>

            @if (canManage()) {
              <p-tabpanel value="settings">
                @if (activeTab() === 'settings' && kind(); as k) {
                  <app-connector-form [kind]="k" [instance]="c" (saved)="onSaved($event)" (deleted)="onDeleted()" (cancelled)="selectTab('overview')" (reloadRequested)="load(c.id)" />
                }
              </p-tabpanel>
            }
          </p-tabpanels>
        </p-tabs>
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
    .target + .target {
      margin-top: 0.75rem;
    }
    .filters {
      margin-bottom: 0.5rem;
    }
  `,
})
export class ConnectorDetailPage implements OnDestroy {
  private readonly api = inject(ConnectorsApi);
  private readonly router = inject(Router);
  private readonly toast = inject(MessageService);
  private readonly session = inject(Session);
  private readonly config = inject(ConfigStatusService);
  protected readonly catalog = inject(Catalog);
  protected readonly i18n = inject(I18n);
  protected readonly confirm = inject(ConfirmationService);

  readonly id = input.required<string>();
  readonly tab = input<string | undefined>();
  /** `?stale=true|false` preset for the objects tab. */
  readonly stale = input<string | undefined>();

  protected readonly instance = signal<ConnectorInstance | null>(null);
  protected readonly kind = signal<ConnectorKind | null>(null);
  protected readonly notFound = signal(false);
  protected readonly loadError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly testing = signal(false);
  protected readonly testResult = signal<TestResult | null>(null);
  protected readonly activeRun = signal<ConnectorRunSummary | ConnectorRun | null>(null);

  protected readonly runs = signal<ConnectorRun[]>([]);
  protected readonly runsLoading = signal(false);
  protected readonly runsCursor = signal<string | null>(null);
  protected readonly runStatus = signal<ConnectorRunStatus | null>(null);
  protected readonly runDry = signal<boolean | null>(null);

  protected readonly links = signal<ConnectorLink[]>([]);
  protected readonly linksLoading = signal(false);
  protected readonly linksCursor = signal<string | null>(null);
  protected readonly linkType = signal<string | null>(null);
  protected readonly linkStale = signal<boolean | null>(null);
  protected linkQ = '';

  private poll: ReturnType<typeof setTimeout> | undefined;

  protected readonly canManage = computed(() => this.session.has('connectors:manage'));
  protected readonly activeTab = computed<ConnectorTab>(() => {
    const t = this.tab() as ConnectorTab | undefined;
    if (!t || !TABS.includes(t)) return 'overview';
    if (t === 'settings' && !this.canManage()) return 'overview';
    return t;
  });
  protected readonly statusOptions = computed(() => {
    this.i18n.lang();
    return CONNECTOR_RUN_STATUSES.map((s) => ({ value: s, label: this.i18n.t(`runs.status.${s}`) }));
  });
  protected readonly dryOptions = computed(() => {
    this.i18n.lang();
    return [
      { value: false, label: this.i18n.t('connectors.realRuns') },
      { value: true, label: this.i18n.t('connectors.dryRuns') },
    ];
  });
  protected readonly staleOptions = computed(() => {
    this.i18n.lang();
    return [
      { value: true, label: this.i18n.t('assets.stale.only') },
      { value: false, label: this.i18n.t('assets.stale.notStale') },
    ];
  });
  protected readonly typeOptions = computed(() => (this.kind()?.targets ?? []).map((t) => ({ value: t.type_key, label: t.type_name })));

  constructor() {
    void this.catalog.loadTypes().catch(() => undefined);
    void this.config.load();
    effect(() => {
      const id = this.id();
      untracked(() => void this.load(id));
    });
    effect(() => {
      const tab = this.activeTab();
      const stale = this.stale();
      untracked(() => {
        if (!this.instance()) return;
        if (tab === 'runs') void this.loadRuns();
        if (tab === 'objects') {
          this.linkStale.set(stale === 'true' ? true : stale === 'false' ? false : this.linkStale());
          void this.loadLinks();
        }
      });
    });
  }

  ngOnDestroy(): void {
    clearTimeout(this.poll);
  }

  protected async load(id: string): Promise<void> {
    clearTimeout(this.poll);
    this.notFound.set(false);
    this.loadError.set(null);
    try {
      const instance = await this.api.get(id, { silent: true });
      this.instance.set(instance);
      this.activeRun.set(instance.active_run);
      if (this.kind()?.key !== instance.kind) {
        this.kind.set(await this.api.kind(instance.kind, { silent: true }).catch(() => null));
      }
      if (instance.active_run) this.schedulePoll(instance.active_run.id);
      const tab = this.activeTab();
      if (tab === 'runs') void this.loadRuns();
      if (tab === 'objects') {
        const stale = this.stale();
        if (stale === 'true' || stale === 'false') this.linkStale.set(stale === 'true');
        void this.loadLinks();
      }
    } catch (err) {
      const p = problemOf(err);
      this.instance.set(null);
      if (p?.status === 404) this.notFound.set(true);
      else this.loadError.set(problemMessage(p) || p?.title || this.i18n.t('errors.loadFailed'));
    }
  }

  /** Live counts of the active run (every 2 s while queued or running), then a reload. */
  private schedulePoll(runId: string): void {
    clearTimeout(this.poll);
    this.poll = setTimeout(async () => {
      try {
        const run = await this.api.getRun(runId, { silent: true });
        this.activeRun.set(run);
        if (ACTIVE.includes(run.status)) this.schedulePoll(runId);
        else await this.load(this.id());
      } catch {
        await this.load(this.id());
      }
    }, 2000);
  }

  protected selectTab(tab: string | number | undefined): void {
    void this.router.navigate([], {
      queryParams: { tab: tab === 'overview' ? null : tab, stale: null },
      queryParamsHandling: 'merge',
      replaceUrl: true,
    });
  }

  protected rulesFor(c: ConnectorInstance, t: ConnectorTarget): string[][] {
    return (c.effective_match_rules as Partial<Record<string, string[][]>>)[t.type_key] ?? t.match_rules;
  }

  protected duration(ms: number | null): string {
    return formatDuration(ms);
  }

  protected async run(dryRun: boolean): Promise<void> {
    const c = this.instance();
    if (!c) return;
    this.busy.set(true);
    try {
      const run = await startRun(this.api, this.toast, this.i18n, c, dryRun);
      if (!run) return;
      if (dryRun) await this.router.navigate(['/connectors', c.id, 'runs', run.id]);
      else await this.load(c.id);
    } finally {
      this.busy.set(false);
    }
  }

  protected async cancel(runId: string): Promise<void> {
    this.busy.set(true);
    try {
      await this.api.cancelRun(runId);
      this.toast.add({ severity: 'info', summary: this.i18n.t('connectors.cancelRequested'), life: 3000 });
      await this.load(this.id());
    } catch {
      // Shown by the global handler (409 when the run already finished).
      await this.load(this.id());
    } finally {
      this.busy.set(false);
    }
  }

  protected async test(): Promise<void> {
    const c = this.instance();
    if (!c) return;
    this.testing.set(true);
    try {
      this.testResult.set(await this.api.test(c.id, {}));
    } catch {
      this.testResult.set(null);
    } finally {
      this.testing.set(false);
    }
  }

  protected async loadRuns(more = false): Promise<void> {
    const c = this.instance();
    if (!c) return;
    this.runsLoading.set(true);
    try {
      const page = await this.api.runs(c.id, {
        status: this.runStatus(),
        dry_run: this.runDry(),
        limit: PAGE,
        cursor: more ? this.runsCursor() : null,
      });
      this.runs.set(more ? [...this.runs(), ...page.items] : page.items);
      this.runsCursor.set(page.next_cursor);
    } catch {
      if (!more) this.runs.set([]);
    } finally {
      this.runsLoading.set(false);
    }
  }

  protected setLinkStale(value: boolean | null): void {
    this.linkStale.set(value ?? null);
    void this.loadLinks();
  }

  protected async loadLinks(more = false): Promise<void> {
    const c = this.instance();
    if (!c) return;
    this.linksLoading.set(true);
    try {
      const page = await this.api.links(c.id, {
        type: this.linkType(),
        stale: this.linkStale(),
        q: this.linkQ.trim() || null,
        limit: PAGE,
        cursor: more ? this.linksCursor() : null,
      });
      this.links.set(more ? [...this.links(), ...page.items] : page.items);
      this.linksCursor.set(page.next_cursor);
    } catch {
      if (!more) this.links.set([]);
    } finally {
      this.linksLoading.set(false);
    }
  }

  protected onSaved(c: ConnectorInstance): void {
    this.instance.set(c);
    this.activeRun.set(c.active_run);
  }

  protected onDeleted(): void {
    void this.router.navigate(['/connectors']);
  }
}
