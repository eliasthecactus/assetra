import { JsonPipe } from '@angular/common';
import { Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { MessageService } from 'primeng/api';
import { ButtonModule } from 'primeng/button';
import { DialogModule } from 'primeng/dialog';
import { DrawerModule } from 'primeng/drawer';
import { InputTextModule } from 'primeng/inputtext';
import { MessageModule } from 'primeng/message';
import { MultiSelectModule } from 'primeng/multiselect';
import { SelectModule } from 'primeng/select';
import { TableModule } from 'primeng/table';
import { TabsModule } from 'primeng/tabs';
import { TagModule } from 'primeng/tag';
import { ToggleSwitchModule } from 'primeng/toggleswitch';
import { JobsApi } from '../../api/jobs.api';
import {
  EventDelivery,
  EventDeliveryStatus,
  JOB_RUN_STATUSES,
  JOB_TRIGGERS,
  JobDefinition,
  JobRun,
  JobRunStatus,
  JobSchedule,
  JobTrigger,
  RunnerStatus,
} from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n, TranslatePipe } from '../../core/i18n/i18n.service';
import { problemMessage, problemOf } from '../../core/problem';
import { SchemaFormModel } from '../../schema-ui/json-schema';
import { SchemaFormComponent } from '../../schema-ui/schema-form.component';
import { ScheduleEditorComponent } from '../../schema-ui/schedule-editor.component';
import { formatDuration, RunStatusComponent } from '../connectors/run-ui';
import { noRunnerAlive } from '../connectors/runner-warning.component';

export type JobsTab = 'schedules' | 'runs' | 'events' | 'runners';
const TABS: JobsTab[] = ['schedules', 'runs', 'events', 'runners'];
const PAGE = 50;

interface ScheduleDraft {
  schedule: JobSchedule;
  cron: string | null;
  timezone: string;
  error: string | null;
}

/** `/admin/jobs`: schedules, job runs (trigger, retry, cancel), durable event deliveries and runners. */
@Component({
  selector: 'app-admin-jobs-page',
  imports: [
    JsonPipe,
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
    TabsModule,
    TagModule,
    ToggleSwitchModule,
    TranslatePipe,
    SchemaFormComponent,
    ScheduleEditorComponent,
    RunStatusComponent,
  ],
  template: `
    <section class="page">
      <header class="page-header">
        <div class="title"><h1>{{ 'jobs.title' | t }}</h1></div>
        <div class="actions">
          <p-button icon="pi pi-refresh" [text]="true" [ariaLabel]="'common.refresh' | t" (onClick)="reload()" />
        </div>
      </header>
      <p class="muted">{{ 'jobs.intro' | t }}</p>
      @if (noRunner()) {
        <p-message severity="warn" icon="pi pi-exclamation-triangle" data-testid="runner-warning">{{ 'jobs.noRunner' | t }}</p-message>
      }
      @if (loadError()) {
        <p-message severity="error" [text]="loadError()!" />
      }

      <p-tabs [value]="activeTab()" (valueChange)="selectTab($event)">
        <p-tablist>
          <p-tab value="schedules" data-testid="tab-schedules">{{ 'jobs.tabs.schedules' | t }}</p-tab>
          <p-tab value="runs" data-testid="tab-runs">{{ 'jobs.tabs.runs' | t }}</p-tab>
          <p-tab value="events" data-testid="tab-events">
            {{ 'jobs.tabs.events' | t }}
            @if (status()?.outbox?.dead) {
              <p-tag severity="danger" [value]="'' + status()!.outbox.dead" />
            }
          </p-tab>
          <p-tab value="runners" data-testid="tab-runners">{{ 'jobs.tabs.runners' | t }}</p-tab>
        </p-tablist>
        <p-tabpanels>
          <p-tabpanel value="schedules">
            <p-table [value]="schedules()" dataKey="key" styleClass="dense" data-testid="schedule-table">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'jobs.owner' | t }}</th>
                  <th scope="col">{{ 'jobs.cron' | t }}</th>
                  <th scope="col">{{ 'jobs.nextRun' | t }}</th>
                  <th scope="col">{{ 'jobs.lastRun' | t }}</th>
                  <th scope="col">{{ 'common.enabled' | t }}</th>
                  <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
                </tr>
              </ng-template>
              <ng-template #body let-s>
                <tr [attr.data-schedule]="s.key">
                  <td>
                    @if (s.owner.kind === 'connector') {
                      <p-tag severity="info" [value]="'jobs.connector' | t" />
                      <a [routerLink]="['/connectors', s.owner.id]">{{ s.owner.name }}</a>
                    } @else {
                      <span class="mono">{{ s.job_id }}</span>
                    }
                  </td>
                  <td>
                    <code class="mono">{{ s.cron }}</code>
                    <span class="muted small"> ({{ s.timezone }})</span>
                    @if (s.default_cron && s.cron !== s.default_cron) {
                      <div class="muted small">{{ 'jobs.defaultCron' | t: { cron: s.default_cron } }}</div>
                    }
                  </td>
                  <td class="nowrap">
                    {{ s.next_run_at ? i18n.dateTime(s.next_run_at) : '–' }}
                    @if (s.last_skipped_at) {
                      <div class="muted small">{{ 'jobs.lastSkipped' | t: { at: i18n.dateTime(s.last_skipped_at) } }}</div>
                    }
                  </td>
                  <td>
                    @if (s.last_run; as r) {
                      <app-run-status [status]="r.status" />
                      <span class="muted small"> {{ i18n.dateTime(r.finished_at ?? r.started_at) }}</span>
                    } @else {
                      <span class="muted">{{ 'common.never' | t }}</span>
                    }
                  </td>
                  <td>
                    @if (canManage() && s.editable) {
                      <p-toggleswitch [ngModel]="s.enabled" (ngModelChange)="setScheduleEnabled(s, $event)" [ariaLabel]="'jobs.toggleSchedule' | t: { key: s.key }" />
                    } @else {
                      <p-tag [severity]="s.enabled ? 'success' : 'secondary'" [value]="(s.enabled ? 'common.enabled' : 'common.disabled') | t" />
                    }
                  </td>
                  <td>
                    @if (canManage() && s.editable) {
                      <p-button icon="pi pi-pencil" [text]="true" size="small" [ariaLabel]="('common.edit' | t) + ' ' + s.key" (onClick)="editSchedule(s)" [attr.data-testid]="'schedule-edit-' + s.key" />
                    } @else if (!s.editable) {
                      <span class="muted small">{{ 'jobs.editOnConnector' | t }}</span>
                    }
                  </td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr><td colspan="6" class="empty">{{ 'jobs.noSchedules' | t }}</td></tr>
              </ng-template>
            </p-table>
          </p-tabpanel>

          <p-tabpanel value="runs">
            <h2 class="sub">{{ 'jobs.jobsTitle' | t }}</h2>
            <p-table [value]="jobs()" dataKey="id" styleClass="dense" data-testid="job-table">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'jobs.job' | t }}</th>
                  <th scope="col">{{ 'common.description' | t }}</th>
                  <th scope="col">{{ 'jobs.lastRun' | t }}</th>
                  <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
                </tr>
              </ng-template>
              <ng-template #body let-j>
                <tr [attr.data-job]="j.id">
                  <td>
                    <span class="mono">{{ j.id }}</span>
                    @if (!j.enabled) {
                      <p-tag severity="secondary" [value]="'jobs.moduleDisabled' | t" />
                    }
                  </td>
                  <td class="small">{{ j.description }}</td>
                  <td>
                    @if (j.active_run; as r) {
                      <app-run-status [status]="r.status" />
                    } @else if (j.last_run; as r) {
                      <app-run-status [status]="r.status" />
                      <span class="muted small"> {{ i18n.dateTime(r.finished_at ?? r.started_at) }}</span>
                    } @else {
                      <span class="muted">{{ 'common.never' | t }}</span>
                    }
                  </td>
                  <td>
                    @if (canManage() && j.manual && j.enabled) {
                      <p-button icon="pi pi-play" [label]="'jobs.runNow' | t" size="small" [text]="true" [disabled]="!!j.active_run" (onClick)="openTrigger(j)" [attr.data-testid]="'job-run-' + j.id" />
                    }
                  </td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr><td colspan="4" class="empty">{{ 'jobs.noJobs' | t }}</td></tr>
              </ng-template>
            </p-table>

            <h2 class="sub">{{ 'jobs.recentRuns' | t }}</h2>
            <div class="row filters">
              <p-select [options]="jobOptions()" optionLabel="label" optionValue="value" [ngModel]="runJob()" (ngModelChange)="runJob.set($event ?? null); loadRuns()" [showClear]="true" [filter]="true" [placeholder]="'jobs.allJobs' | t" [ariaLabel]="'jobs.job' | t" />
              <p-multiselect [options]="statusOptions()" optionLabel="label" optionValue="value" [ngModel]="runStatuses()" (ngModelChange)="runStatuses.set($event ?? []); loadRuns()" [placeholder]="'connectors.allStatuses' | t" [ariaLabel]="'common.status' | t" display="chip" data-testid="job-run-status-filter" />
              <p-select [options]="triggerOptions()" optionLabel="label" optionValue="value" [ngModel]="runTrigger()" (ngModelChange)="runTrigger.set($event ?? null); loadRuns()" [showClear]="true" [placeholder]="'jobs.allTriggers' | t" [ariaLabel]="'runs.trigger' | t" />
              <label class="small" for="runs-from">{{ 'common.from' | t }}</label>
              <input pInputText id="runs-from" type="date" [ngModel]="runFrom()" (ngModelChange)="runFrom.set($event || null); loadRuns()" />
              <label class="small" for="runs-to">{{ 'common.to' | t }}</label>
              <input pInputText id="runs-to" type="date" [ngModel]="runTo()" (ngModelChange)="runTo.set($event || null); loadRuns()" />
            </div>
            <p-table [value]="runs()" [loading]="runsLoading()" dataKey="id" styleClass="dense" data-testid="job-run-table">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'jobs.job' | t }}</th>
                  <th scope="col">{{ 'common.status' | t }}</th>
                  <th scope="col">{{ 'runs.trigger' | t }}</th>
                  <th scope="col">{{ 'jobs.attempt' | t }}</th>
                  <th scope="col">{{ 'runs.started' | t }}</th>
                  <th scope="col">{{ 'runs.duration' | t }}</th>
                  <th scope="col">{{ 'jobs.error' | t }}</th>
                  <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
                </tr>
              </ng-template>
              <ng-template #body let-r>
                <tr [attr.data-run]="r.id">
                  <td class="mono">{{ r.job_id }}</td>
                  <td>
                    <app-run-status [status]="r.status" />
                    @if (r.cancel_requested) {
                      <span class="muted small"> {{ 'jobs.cancelRequested' | t }}</span>
                    }
                  </td>
                  <td>{{ 'runs.triggers.' + r.trigger | t }}</td>
                  <td>{{ r.attempt }}/{{ r.max_attempts }}</td>
                  <td class="nowrap">{{ r.started_at ? i18n.dateTime(r.started_at) : i18n.dateTime(r.run_after) }}</td>
                  <td class="nowrap">{{ duration(r.duration_ms) }}</td>
                  <td class="small error-cell">{{ r.error ?? '' }}</td>
                  <td class="nowrap">
                    <p-button icon="pi pi-info-circle" [text]="true" size="small" [ariaLabel]="'common.details' | t" (onClick)="openRun(r)" />
                    @if (canManage()) {
                      @if (r.status === 'failed' || r.status === 'cancelled') {
                        @if (!r.links.connector_run_id) {
                          <p-button icon="pi pi-replay" [text]="true" size="small" [ariaLabel]="'jobs.retry' | t" (onClick)="retry(r)" [attr.data-testid]="'job-retry-' + r.id" />
                        }
                      }
                      @if (r.status === 'queued' || r.status === 'running') {
                        <p-button icon="pi pi-stop" [text]="true" size="small" severity="danger" [ariaLabel]="'jobs.cancel' | t" [disabled]="r.cancel_requested" (onClick)="cancel(r)" [attr.data-testid]="'job-cancel-' + r.id" />
                      }
                    }
                  </td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr><td colspan="8" class="empty">{{ 'jobs.noRuns' | t }}</td></tr>
              </ng-template>
            </p-table>
            @if (runsCursor()) {
              <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="loadRuns(true)" />
            }
          </p-tabpanel>

          <p-tabpanel value="events">
            <div class="row filters">
              <p-select [options]="deliveryStatusOptions()" optionLabel="label" optionValue="value" [ngModel]="deliveryStatus()" (ngModelChange)="deliveryStatus.set($event ?? null); loadDeliveries()" [showClear]="true" [placeholder]="'connectors.allStatuses' | t" [ariaLabel]="'common.status' | t" data-testid="delivery-status" />
              <p-select [options]="subscriberOptions()" optionLabel="label" optionValue="value" [ngModel]="deliverySubscriber()" (ngModelChange)="deliverySubscriber.set($event ?? null); loadDeliveries()" [showClear]="true" [placeholder]="'jobs.allSubscribers' | t" [ariaLabel]="'jobs.subscriber' | t" />
              <input pInputText [placeholder]="'jobs.eventName' | t" [attr.aria-label]="'jobs.eventName' | t" [(ngModel)]="deliveryEvent" (keydown.enter)="loadDeliveries()" />
            </div>
            <p-table [value]="deliveries()" [loading]="deliveriesLoading()" dataKey="id" styleClass="dense" data-testid="delivery-table">
              <ng-template #header>
                <tr>
                  <th scope="col">{{ 'jobs.event' | t }}</th>
                  <th scope="col">{{ 'jobs.subscriber' | t }}</th>
                  <th scope="col">{{ 'common.status' | t }}</th>
                  <th scope="col">{{ 'jobs.attempts' | t }}</th>
                  <th scope="col">{{ 'jobs.error' | t }}</th>
                  <th scope="col"><span class="sr-only">{{ 'common.actions' | t }}</span></th>
                </tr>
              </ng-template>
              <ng-template #body let-d>
                <tr [attr.data-delivery]="d.id">
                  <td>
                    <span class="mono">{{ d.event_name }}</span>
                    <div class="muted small">{{ i18n.dateTime(d.event_at) }}</div>
                    <details>
                      <summary class="small">{{ 'jobs.payload' | t }}</summary>
                      <pre class="mono small">{{ d.payload | json }}</pre>
                    </details>
                  </td>
                  <td class="mono small">{{ d.subscriber }}</td>
                  <td><p-tag [severity]="deliverySeverity(d.status)" [value]="'jobs.deliveryStatus.' + d.status | t" /></td>
                  <td>
                    {{ d.attempts }}
                    @if (d.next_attempt_at && d.status === 'pending') {
                      <div class="muted small">{{ 'jobs.nextAttempt' | t: { at: i18n.dateTime(d.next_attempt_at) } }}</div>
                    }
                  </td>
                  <td class="small error-cell">{{ d.last_error ?? '' }}</td>
                  <td>
                    @if (canManage() && d.status === 'dead') {
                      <p-button icon="pi pi-replay" [label]="'jobs.retry' | t" size="small" [text]="true" (onClick)="retryDelivery(d)" [attr.data-testid]="'delivery-retry-' + d.id" />
                    }
                  </td>
                </tr>
              </ng-template>
              <ng-template #emptymessage>
                <tr><td colspan="6" class="empty">{{ 'jobs.noDeliveries' | t }}</td></tr>
              </ng-template>
            </p-table>
            @if (deliveriesCursor()) {
              <p-button [label]="'common.loadMore' | t" [text]="true" (onClick)="loadDeliveries(true)" />
            }
          </p-tabpanel>

          <p-tabpanel value="runners">
            @if (status(); as st) {
              <div class="numbers" data-testid="runner-numbers">
                <div class="panel"><span class="muted small">{{ 'jobs.queue.queued' | t }}</span><strong>{{ st.queue.queued }}</strong></div>
                <div class="panel"><span class="muted small">{{ 'jobs.queue.due' | t }}</span><strong>{{ st.queue.due }}</strong></div>
                <div class="panel"><span class="muted small">{{ 'jobs.queue.running' | t }}</span><strong>{{ st.queue.running }}</strong></div>
                <div class="panel"><span class="muted small">{{ 'jobs.queue.failed24h' | t }}</span><strong>{{ st.queue.failed_24h }}</strong></div>
                <div class="panel"><span class="muted small">{{ 'jobs.outbox.pending' | t }}</span><strong>{{ st.outbox.pending }}</strong></div>
                <div class="panel"><span class="muted small">{{ 'jobs.outbox.retrying' | t }}</span><strong>{{ st.outbox.retrying }}</strong></div>
                <div class="panel"><span class="muted small">{{ 'jobs.outbox.dead' | t }}</span><strong>{{ st.outbox.dead }}</strong></div>
              </div>
              @if (st.queue.oldest_due_at) {
                <p class="muted small">{{ 'jobs.queue.oldestDue' | t: { at: i18n.dateTime(st.queue.oldest_due_at) } }}</p>
              }
              <p-table [value]="st.workers" dataKey="id" styleClass="dense" data-testid="worker-table">
                <ng-template #header>
                  <tr>
                    <th scope="col">{{ 'jobs.worker' | t }}</th>
                    <th scope="col">{{ 'common.status' | t }}</th>
                    <th scope="col">{{ 'common.version' | t }}</th>
                    <th scope="col">{{ 'jobs.load' | t }}</th>
                    <th scope="col">{{ 'jobs.lastSeen' | t }}</th>
                  </tr>
                </ng-template>
                <ng-template #body let-w>
                  <tr>
                    <td>
                      <span class="mono">{{ w.hostname }}:{{ w.pid }}</span>
                      @if (w.in_process) {
                        <p-tag severity="secondary" [value]="'jobs.inProcess' | t" />
                      }
                    </td>
                    <td><p-tag [severity]="w.alive ? 'success' : 'danger'" [value]="(w.alive ? 'jobs.alive' : 'jobs.dead') | t" /></td>
                    <td class="mono">{{ w.version }}</td>
                    <td>{{ w.running }}/{{ w.concurrency }}</td>
                    <td class="nowrap">{{ i18n.dateTime(w.last_seen_at) }}</td>
                  </tr>
                </ng-template>
                <ng-template #emptymessage>
                  <tr><td colspan="5" class="empty">{{ 'jobs.noWorkers' | t }}</td></tr>
                </ng-template>
              </p-table>
            }
          </p-tabpanel>
        </p-tabpanels>
      </p-tabs>
    </section>

    <p-dialog [visible]="!!scheduleDraft()" (visibleChange)="!$event && scheduleDraft.set(null)" [modal]="true" [header]="'jobs.editSchedule' | t" [style]="{ width: 'min(40rem, 95vw)' }">
      @if (scheduleDraft(); as d) {
        <div class="stack" data-testid="schedule-dialog">
          <p class="mono">{{ d.schedule.job_id }}</p>
          <app-schedule-editor [cron]="d.cron" (cronChange)="d.cron = $event" [timezone]="d.timezone" (timezoneChange)="d.timezone = $event" [allowManual]="false" idPrefix="js-" [serverError]="d.error" />
          <div class="form-actions">
            @if (d.schedule.default_cron) {
              <p-button [label]="'jobs.resetDefault' | t: { cron: d.schedule.default_cron }" severity="secondary" [text]="true" (onClick)="saveSchedule(true)" data-testid="schedule-reset" />
            }
            <span class="spacer"></span>
            <p-button [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="scheduleDraft.set(null)" />
            <p-button [label]="'common.save' | t" icon="pi pi-check" (onClick)="saveSchedule(false)" data-testid="schedule-save" />
          </div>
        </div>
      }
    </p-dialog>

    <p-dialog [visible]="!!triggering()" (visibleChange)="!$event && triggering.set(null)" [modal]="true" [header]="'jobs.runNowTitle' | t: { job: triggering()?.id ?? '' }" [style]="{ width: 'min(40rem, 95vw)' }">
      @if (triggering(); as j) {
        <div class="stack" data-testid="trigger-dialog">
          <p class="small">{{ j.description }}</p>
          @if (payloadModel(); as pm) {
            <app-schema-form [model]="pm" idPrefix="payload-" testId="payload-form" />
          }
          @if (triggerError()) {
            <p-message severity="error" [text]="triggerError()!" />
          }
          <div class="form-actions">
            <p-button [label]="'common.cancel' | t" severity="secondary" [text]="true" (onClick)="triggering.set(null)" />
            <p-button [label]="'jobs.runNow' | t" icon="pi pi-play" (onClick)="trigger()" data-testid="trigger-confirm" />
          </div>
        </div>
      }
    </p-dialog>

    <p-drawer [visible]="!!runDetail()" (visibleChange)="!$event && runDetail.set(null)" position="right" [style]="{ width: 'min(34rem, 100vw)' }" [header]="runDetail()?.job_id ?? ''">
      @if (runDetail(); as r) {
        <div class="stack" data-testid="job-run-detail">
          <app-run-status [status]="r.status" />
          <dl class="kv small">
            <dt>ID</dt>
            <dd class="mono">{{ r.id }}</dd>
            <dt>{{ 'runs.trigger' | t }}</dt>
            <dd>{{ 'runs.triggers.' + r.trigger | t }}@if (r.triggered_by) { · {{ r.triggered_by.display_name }} }</dd>
            <dt>{{ 'jobs.attempt' | t }}</dt>
            <dd>{{ r.attempt }}/{{ r.max_attempts }}</dd>
            <dt>{{ 'runs.started' | t }}</dt>
            <dd>{{ r.started_at ? i18n.dateTime(r.started_at) : '–' }}</dd>
            <dt>{{ 'runs.finished' | t }}</dt>
            <dd>{{ r.finished_at ? i18n.dateTime(r.finished_at) : '–' }}</dd>
            @if (r.worker_id) {
              <dt>{{ 'jobs.worker' | t }}</dt>
              <dd class="mono">{{ r.worker_id }}</dd>
            }
            @if (r.links.connector_run_id) {
              <dt>{{ 'jobs.connectorRun' | t }}</dt>
              <dd class="mono">{{ r.links.connector_run_id }}</dd>
            }
          </dl>
          @if (r.error) {
            <p-message severity="error"><span class="pre">{{ r.error }}</span></p-message>
          }
          <h3>{{ 'jobs.payload' | t }}</h3>
          <pre class="mono small">{{ r.payload | json }}</pre>
          @if (r.result) {
            <h3>{{ 'jobs.result' | t }}</h3>
            <pre class="mono small">{{ r.result | json }}</pre>
          }
          @if (attempts().length > 1) {
            <h3>{{ 'jobs.attempts' | t }}</h3>
            <ol class="attempts">
              @for (a of attempts(); track a.id) {
                <li>
                  <app-run-status [status]="a.status" /> <span class="small">{{ a.started_at ? i18n.dateTime(a.started_at) : '' }}</span>
                  @if (a.error) {
                    <div class="small error-text">{{ a.error }}</div>
                  }
                </li>
              }
            </ol>
          }
        </div>
      }
    </p-drawer>
  `,
  styles: `
    h2.sub {
      font-size: 1rem;
      margin: 0.75rem 0 0.5rem;
    }
    .filters {
      margin-bottom: 0.5rem;
    }
    .numbers {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(9rem, 1fr));
      gap: 0.5rem;
      margin-bottom: 0.75rem;
      .panel {
        display: flex;
        flex-direction: column;
        padding: 0.5rem 0.75rem;
      }
      strong {
        font-size: 1.3rem;
      }
    }
    .error-cell {
      max-width: 22rem;
      overflow-wrap: anywhere;
    }
    pre {
      white-space: pre-wrap;
      margin: 0;
    }
    .pre {
      white-space: pre-line;
    }
    .attempts {
      padding-left: 1.2rem;
    }
  `,
})
export class JobsPage {
  private readonly api = inject(JobsApi);
  private readonly router = inject(Router);
  private readonly toast = inject(MessageService);
  private readonly session = inject(Session);
  protected readonly i18n = inject(I18n);

  readonly tab = input<string | undefined>();

  protected readonly jobs = signal<JobDefinition[]>([]);
  protected readonly schedules = signal<JobSchedule[]>([]);
  protected readonly status = signal<RunnerStatus | null>(null);
  protected readonly loadError = signal<string | null>(null);

  protected readonly runs = signal<JobRun[]>([]);
  protected readonly runsLoading = signal(false);
  protected readonly runsCursor = signal<string | null>(null);
  protected readonly runJob = signal<string | null>(null);
  protected readonly runStatuses = signal<JobRunStatus[]>([]);
  protected readonly runTrigger = signal<JobTrigger | null>(null);
  protected readonly runFrom = signal<string | null>(null);
  protected readonly runTo = signal<string | null>(null);
  protected readonly runDetail = signal<JobRun | null>(null);
  protected readonly attempts = signal<JobRun[]>([]);

  protected readonly deliveries = signal<EventDelivery[]>([]);
  protected readonly deliveriesLoading = signal(false);
  protected readonly deliveriesCursor = signal<string | null>(null);
  protected readonly deliveryStatus = signal<EventDeliveryStatus | null>('dead');
  protected readonly deliverySubscriber = signal<string | null>(null);
  protected readonly subscribers = signal<string[]>([]);
  protected deliveryEvent = '';

  protected readonly scheduleDraft = signal<ScheduleDraft | null>(null);
  protected readonly triggering = signal<JobDefinition | null>(null);
  protected readonly payloadModel = signal<SchemaFormModel | null>(null);
  protected readonly triggerError = signal<string | null>(null);

  protected readonly canManage = computed(() => this.session.has('admin.jobs:manage'));
  protected readonly noRunner = computed(() => noRunnerAlive(this.status()));
  protected readonly activeTab = computed<JobsTab>(() => {
    const t = this.tab() as JobsTab | undefined;
    return t && TABS.includes(t) ? t : 'schedules';
  });
  protected readonly jobOptions = computed(() => this.jobs().map((j) => ({ value: j.id, label: j.id })));
  protected readonly subscriberOptions = computed(() => this.subscribers().map((s) => ({ value: s, label: s })));
  protected readonly statusOptions = computed(() => {
    this.i18n.lang();
    return JOB_RUN_STATUSES.map((s) => ({ value: s, label: this.i18n.t(`runs.status.${s}`) }));
  });
  protected readonly triggerOptions = computed(() => {
    this.i18n.lang();
    return JOB_TRIGGERS.map((s) => ({ value: s, label: this.i18n.t(`runs.triggers.${s}`) }));
  });
  protected readonly deliveryStatusOptions = computed(() => {
    this.i18n.lang();
    return (['pending', 'delivered', 'dead'] as EventDeliveryStatus[]).map((s) => ({ value: s, label: this.i18n.t(`jobs.deliveryStatus.${s}`) }));
  });

  constructor() {
    void this.reload();
    effect(() => {
      const tab = this.activeTab();
      untracked(() => {
        if (tab === 'runs') void this.loadRuns();
        if (tab === 'events') void this.loadDeliveries();
      });
    });
  }

  protected async reload(): Promise<void> {
    try {
      const [jobs, schedules, status] = await Promise.all([
        this.api.jobs({ silent: true }),
        this.api.schedules({ silent: true }),
        this.api.status({ silent: true }),
      ]);
      this.jobs.set(jobs.items);
      this.schedules.set(schedules.items);
      this.status.set(status);
      this.loadError.set(null);
    } catch (err) {
      this.loadError.set(problemMessage(problemOf(err)) || this.i18n.t('errors.loadFailed'));
    }
    this.api.subscribers({ silent: true }).then(
      (r) => this.subscribers.set(r.items.map((s) => s.id)),
      () => this.subscribers.set([]),
    );
    if (this.activeTab() === 'runs') void this.loadRuns();
    if (this.activeTab() === 'events') void this.loadDeliveries();
  }

  protected selectTab(tab: string | number | undefined): void {
    void this.router.navigate([], { queryParams: { tab: tab === 'schedules' ? null : tab }, queryParamsHandling: 'merge', replaceUrl: true });
  }

  protected duration(ms: number | null): string {
    return formatDuration(ms);
  }

  protected deliverySeverity(s: EventDeliveryStatus): 'success' | 'info' | 'danger' {
    return s === 'delivered' ? 'success' : s === 'dead' ? 'danger' : 'info';
  }

  /* Schedules */

  protected async setScheduleEnabled(s: JobSchedule, enabled: boolean): Promise<void> {
    try {
      const updated = await this.api.updateSchedule(s.key, { enabled });
      this.schedules.update((list) => list.map((x) => (x.key === s.key ? updated : x)));
    } catch {
      this.schedules.update((list) => [...list]);
    }
  }

  protected editSchedule(s: JobSchedule): void {
    this.scheduleDraft.set({ schedule: s, cron: s.cron, timezone: s.timezone, error: null });
  }

  protected async saveSchedule(reset: boolean): Promise<void> {
    const d = this.scheduleDraft();
    if (!d) return;
    const body = reset ? { cron: null } : { cron: d.cron, timezone: d.timezone };
    try {
      const updated = await this.api.updateSchedule(d.schedule.key, body, { silent: true });
      this.schedules.update((list) => list.map((x) => (x.key === updated.key ? updated : x)));
      this.scheduleDraft.set(null);
      this.toast.add({ severity: 'success', summary: this.i18n.t('common.saved'), life: 3000 });
    } catch (err) {
      const p = problemOf(err);
      this.scheduleDraft.set({ ...d, error: problemMessage(p) || p?.title || this.i18n.t('errors.generic') });
    }
  }

  /* Runs */

  async loadRuns(more = false): Promise<void> {
    this.runsLoading.set(true);
    try {
      const page = await this.api.runs(
        {
          job_id: this.runJob(),
          status: this.runStatuses().length ? this.runStatuses() : null,
          trigger: this.runTrigger(),
          from: this.runFrom(),
          to: this.runTo(),
          limit: PAGE,
          cursor: more ? this.runsCursor() : null,
        },
        { silent: true },
      );
      this.runs.set(more ? [...this.runs(), ...page.items] : page.items);
      this.runsCursor.set(page.next_cursor);
    } catch {
      if (!more) this.runs.set([]);
    } finally {
      this.runsLoading.set(false);
    }
  }

  /** Detail drawer with the chain of attempts (`retry_of`). */
  protected async openRun(r: JobRun): Promise<void> {
    this.runDetail.set(r);
    const chain: JobRun[] = [r];
    let prev = r.retry_of;
    while (prev && chain.length < 10) {
      const known = this.runs().find((x) => x.id === prev);
      const run = known ?? (await this.api.run(prev, { silent: true }).catch(() => null));
      if (!run) break;
      chain.push(run);
      prev = run.retry_of;
    }
    this.attempts.set(chain.reverse());
  }

  protected async retry(r: JobRun): Promise<void> {
    try {
      await this.api.retry(r.id);
      this.toast.add({ severity: 'success', summary: this.i18n.t('jobs.retried', { job: r.job_id }), life: 3000 });
      await this.loadRuns();
    } catch {
      // Shown by the global handler.
    }
  }

  protected async cancel(r: JobRun): Promise<void> {
    try {
      const updated = await this.api.cancel(r.id);
      this.runs.update((list) => list.map((x) => (x.id === r.id ? updated : x)));
    } catch {
      await this.loadRuns();
    }
  }

  protected openTrigger(j: JobDefinition): void {
    this.triggerError.set(null);
    this.payloadModel.set(j.payload_schema ? new SchemaFormModel(j.payload_schema, null, true) : null);
    this.triggering.set(j);
  }

  protected async trigger(): Promise<void> {
    const j = this.triggering();
    if (!j) return;
    const model = this.payloadModel();
    if (model && !model.validate()) return;
    try {
      await this.api.trigger(j.id, model ? model.value() : null, { silent: true });
      this.triggering.set(null);
      this.toast.add({ severity: 'success', summary: this.i18n.t('jobs.triggered', { job: j.id }), life: 3000 });
      await this.reload();
    } catch (err) {
      const p = problemOf(err);
      const rest = model ? model.applyServerErrors(p?.errors ?? [], 'payload') : (p?.errors ?? []);
      const active = p?.status === 409 && typeof p['run_id'] === 'string';
      this.triggerError.set(
        active
          ? this.i18n.t('jobs.alreadyActive')
          : [p?.detail, ...rest.map((e) => (e.field ? `${e.field}: ${e.message}` : e.message))].filter(Boolean).join('\n') ||
              p?.title ||
              this.i18n.t('errors.generic'),
      );
    }
  }

  /* Events */

  async loadDeliveries(more = false): Promise<void> {
    this.deliveriesLoading.set(true);
    try {
      const page = await this.api.deliveries(
        {
          status: this.deliveryStatus(),
          subscriber: this.deliverySubscriber(),
          event: this.deliveryEvent.trim() || null,
          limit: PAGE,
          cursor: more ? this.deliveriesCursor() : null,
        },
        { silent: true },
      );
      this.deliveries.set(more ? [...this.deliveries(), ...page.items] : page.items);
      this.deliveriesCursor.set(page.next_cursor);
    } catch {
      if (!more) this.deliveries.set([]);
    } finally {
      this.deliveriesLoading.set(false);
    }
  }

  protected async retryDelivery(d: EventDelivery): Promise<void> {
    try {
      const updated = await this.api.retryDelivery(d.id);
      this.deliveries.update((list) =>
        this.deliveryStatus() === 'dead' ? list.filter((x) => x.id !== d.id) : list.map((x) => (x.id === d.id ? updated : x)),
      );
      this.toast.add({ severity: 'success', summary: this.i18n.t('jobs.deliveryRetried'), life: 3000 });
    } catch {
      // Shown by the global handler.
    }
  }
}
