import { Component, computed, inject, OnDestroy, OnInit, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { MessageModule } from 'primeng/message';
import { TableModule } from 'primeng/table';
import { TagModule } from 'primeng/tag';
import { ToggleSwitchModule } from 'primeng/toggleswitch';
import { TooltipModule } from 'primeng/tooltip';
import { ConnectorsApi } from '../../api/connectors.api';
import { ConnectorInstance } from '../../api/models';
import { CanDirective } from '../../core/auth/can.directive';
import { Session } from '../../core/auth/session.service';
import { ConfigStatusService } from '../../core/config-status.service';
import { askReloadOnConflict, isConflict } from '../../core/conflict';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { ManagedBadgeComponent } from '../../ui/config/managed-badge.component';
import { RunCountsComponent, RunStatusComponent } from './run-ui';
import { RunnerWarningComponent } from './runner-warning.component';
import { startRun } from './run-actions';

/** Connector instances: status, schedule, last run; enable/disable, run now, dry run. */
@Component({
  selector: 'app-connector-list-page',
  imports: [
    FormsModule,
    RouterLink,
    ButtonModule,
    MessageModule,
    TableModule,
    TagModule,
    ToggleSwitchModule,
    TooltipModule,
    CanDirective,
    TranslatePipe,
    ManagedBadgeComponent,
    RunCountsComponent,
    RunStatusComponent,
    RunnerWarningComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title">
          <h1>{{ 'connectors.title' | t }}</h1>
          <span class="muted">{{ 'connectors.count' | t: { n: items().length } }}</span>
        </div>
        <div class="actions">
          <a class="p-button p-component p-button-secondary p-button-outlined" routerLink="/connectors/review" data-testid="review-link">
            <i class="pi pi-inbox" aria-hidden="true"></i><span>{{ 'connectors.review.title' | t }}</span>
            @if (openProposals()) {
              <span class="count-badge">{{ openProposals() }}</span>
            }
          </a>
          <a *can="'connectors:manage'" class="p-button p-component" routerLink="/connectors/new" data-testid="connector-new">
            <i class="pi pi-plus" aria-hidden="true"></i><span>{{ 'connectors.new' | t }}</span>
          </a>
        </div>
      </header>
      <p class="muted">{{ 'connectors.intro' | t }}</p>
      <app-runner-warning />

      @if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      }
      <p-table [value]="items()" [loading]="loading()" dataKey="id" styleClass="dense" data-testid="connector-table">
        <ng-template #header>
          <tr>
            <th scope="col">{{ 'common.name' | t }}</th>
            <th scope="col">{{ 'connectors.kind' | t }}</th>
            <th scope="col">{{ 'connectors.mode.label' | t }}</th>
            <th scope="col">{{ 'connectors.schedule' | t }}</th>
            <th scope="col">{{ 'connectors.lastRun' | t }}</th>
            <th scope="col">{{ 'connectors.stale' | t }}</th>
            <th scope="col">{{ 'common.enabled' | t }}</th>
            <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
          </tr>
        </ng-template>
        <ng-template #body let-c>
          <tr [attr.data-connector]="c.id">
            <td>
              <a [routerLink]="['/connectors', c.id]" class="name" data-testid="connector-link">{{ c.name }}</a>
              <app-managed-badge kind="connectors" [key]="c.id" />
              <div class="muted small mono">{{ c.id }}</div>
            </td>
            <td>
              {{ c.kind_name }}
              @if (!c.kind_available) {
                <p-tag severity="warn" [value]="'connectors.unavailable' | t" [pTooltip]="'connectors.unavailableHint' | t: { module: c.module }" />
              }
            </td>
            <td>
              <p-tag [severity]="c.mode === 'propose' ? 'info' : 'secondary'" [value]="'connectors.mode.' + c.mode | t" />
            </td>
            <td>
              @if (c.schedule) {
                <code class="mono small">{{ c.schedule }}</code>
                <div class="muted small">
                  @if (c.next_run_at) {
                    {{ 'connectors.nextRun' | t: { at: i18n.dateTime(c.next_run_at) } }}
                  } @else {
                    {{ 'connectors.noNextRun' | t }}
                  }
                </div>
              } @else {
                <span class="muted">{{ 'schedule.summary.manual' | t }}</span>
              }
            </td>
            <td>
              @if (c.active_run; as r) {
                <app-run-status [status]="r.status" [dryRun]="r.dry_run" [partial]="r.partial" />
                <div><app-run-counts [counts]="r.counts" /></div>
              } @else if (c.last_run; as r) {
                <a [routerLink]="['/connectors', c.id, 'runs', r.id]" class="plain"><app-run-status [status]="r.status" [dryRun]="r.dry_run" [partial]="r.partial" /></a>
                <div class="muted small">{{ i18n.dateTime(r.finished_at ?? r.queued_at) }}</div>
                <div><app-run-counts [counts]="r.counts" /></div>
              } @else {
                <span class="muted">{{ 'connectors.neverRun' | t }}</span>
              }
            </td>
            <td>
              @if (c.stats.stale) {
                <a [routerLink]="['/connectors', c.id]" [queryParams]="{ tab: 'objects', stale: 'true' }">
                  <p-tag severity="warn" [value]="'connectors.staleCount' | t: { n: c.stats.stale }" />
                </a>
              } @else {
                <span class="muted">0</span>
              }
              @if (c.stats.open_proposals) {
                <div>
                  <a [routerLink]="['/connectors/review']" [queryParams]="{ connector: c.id }" class="small">{{ 'connectors.openProposals' | t: { n: c.stats.open_proposals } }}</a>
                </div>
              }
            </td>
            <td>
              @if (canManage()) {
                <p-toggleswitch
                  [ngModel]="c.enabled"
                  (ngModelChange)="setEnabled(c, $event)"
                  [disabled]="toggling() === c.id"
                  [ariaLabel]="'connectors.toggle' | t: { name: c.name }"
                  [attr.data-testid]="'connector-enabled-' + c.id"
                />
              } @else {
                <p-tag [severity]="c.enabled ? 'success' : 'secondary'" [value]="(c.enabled ? 'common.enabled' : 'common.disabled') | t" />
              }
            </td>
            <td class="nowrap">
              <ng-container *can="'connectors:run'">
                <p-button
                  icon="pi pi-play"
                  [text]="true"
                  size="small"
                  [ariaLabel]="'connectors.runNowNamed' | t: { name: c.name }"
                  [pTooltip]="'connectors.runNow' | t"
                  [disabled]="!!c.active_run || !c.enabled || !c.kind_available || busy() === c.id"
                  (onClick)="run(c, false)"
                  [attr.data-testid]="'connector-run-' + c.id"
                />
                <p-button
                  icon="pi pi-eye"
                  [text]="true"
                  size="small"
                  [ariaLabel]="'connectors.dryRunNamed' | t: { name: c.name }"
                  [pTooltip]="'connectors.dryRun' | t"
                  [disabled]="!!c.active_run || !c.kind_available || busy() === c.id"
                  (onClick)="run(c, true)"
                  [attr.data-testid]="'connector-dry-run-' + c.id"
                />
              </ng-container>
              <a
                *can="'connectors:manage'"
                class="p-button p-component p-button-text p-button-sm p-button-icon-only"
                [routerLink]="['/connectors', c.id]"
                [queryParams]="{ tab: 'settings' }"
                [attr.aria-label]="('common.edit' | t) + ' ' + c.name"
              >
                <i class="pi pi-pencil" aria-hidden="true"></i>
              </a>
            </td>
          </tr>
        </ng-template>
        <ng-template #emptymessage>
          <tr>
            <td colspan="8" class="empty">{{ 'connectors.empty' | t }}</td>
          </tr>
        </ng-template>
      </p-table>
    </section>
  `,
  styles: `
    .count-badge {
      margin-left: 0.4rem;
      min-width: 1.4rem;
      padding: 0 0.35rem;
      border-radius: 999px;
      background: var(--p-primary-color);
      color: var(--p-primary-contrast-color);
      font-size: 0.75rem;
      text-align: center;
    }
    a.plain {
      text-decoration: none;
    }
    .name {
      font-weight: 500;
    }
  `,
})
export class ConnectorListPage implements OnInit, OnDestroy {
  private readonly api = inject(ConnectorsApi);
  private readonly router = inject(Router);
  private readonly toast = inject(MessageService);
  private readonly confirm = inject(ConfirmationService);
  private readonly config = inject(ConfigStatusService);
  private readonly session = inject(Session);
  protected readonly i18n = inject(I18n);

  protected readonly items = signal<ConnectorInstance[]>([]);
  protected readonly loading = signal(true);
  protected readonly loadError = signal<string | null>(null);
  protected readonly toggling = signal<string | null>(null);
  protected readonly busy = signal<string | null>(null);
  protected readonly canManage = computed(() => this.session.has('connectors:manage'));
  protected readonly openProposals = computed(() => this.items().reduce((n, c) => n + (c.stats?.open_proposals ?? 0), 0));
  private poll: ReturnType<typeof setTimeout> | undefined;

  ngOnInit(): void {
    void this.config.load();
    void this.load();
  }

  ngOnDestroy(): void {
    clearTimeout(this.poll);
  }

  protected async load(): Promise<void> {
    clearTimeout(this.poll);
    try {
      this.items.set((await this.api.list({}, { silent: true })).items);
      this.loadError.set(null);
    } catch (err) {
      this.loadError.set(problemMessage(problemOf(err)) || this.i18n.t('errors.loadFailed'));
    } finally {
      this.loading.set(false);
    }
    // Refresh while runs are active so their status and live counts move.
    if (this.items().some((c) => c.active_run)) this.poll = setTimeout(() => void this.load(), 5000);
  }

  private replace(c: ConnectorInstance): void {
    this.items.update((list) => list.map((x) => (x.id === c.id ? c : x)));
  }

  protected async setEnabled(c: ConnectorInstance, enabled: boolean): Promise<void> {
    this.toggling.set(c.id);
    try {
      this.replace(await this.api.update(c.id, c.version, { enabled }, { silent: true }));
    } catch (err) {
      this.replace({ ...c });
      if (isConflict(err)) {
        if (await askReloadOnConflict(this.confirm, this.i18n)) await this.load();
      } else {
        const p = problemOf(err);
        this.toast.add({ severity: 'error', summary: p?.title || this.i18n.t('errors.generic'), detail: problemMessage(p), life: 6000 });
      }
    } finally {
      this.toggling.set(null);
    }
  }

  protected async run(c: ConnectorInstance, dryRun: boolean): Promise<void> {
    this.busy.set(c.id);
    try {
      const run = await startRun(this.api, this.toast, this.i18n, c, dryRun);
      if (!run) return;
      if (dryRun) {
        await this.router.navigate(['/connectors', c.id, 'runs', run.id]);
        return;
      }
      await this.load();
    } finally {
      this.busy.set(null);
    }
  }
}
