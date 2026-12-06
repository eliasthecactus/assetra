import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { MetaApi } from '../../api/auth.api';
import { JobsApi } from '../../api/jobs.api';
import { EventDelivery, JobDefinition, JobRun, JobSchedule, RunnerStatus } from '../../api/models';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { JobsPage } from './jobs.page';
import { installResizeObserver } from '../../ui/resize-observer.fixture';

const SCHEDULES: JobSchedule[] = [
  {
    key: 'job:core.purge_sessions',
    job_id: 'core.purge_sessions',
    owner: { kind: 'job', id: 'core.purge_sessions', name: 'core.purge_sessions' },
    cron: '0 3 * * *',
    default_cron: '0 3 * * *',
    timezone: 'UTC',
    enabled: true,
    editable: true,
    next_run_at: '2026-12-06T03:00:00Z',
    last_enqueued_at: null,
    last_skipped_at: null,
    last_run: null,
  },
  {
    key: 'connector:tls-dmz',
    job_id: 'connectors.run',
    owner: { kind: 'connector', id: 'tls-dmz', name: 'DMZ certificates' },
    cron: '0 */6 * * *',
    default_cron: null,
    timezone: 'Europe/Zurich',
    enabled: true,
    editable: false,
    next_run_at: '2026-12-05T12:00:00Z',
    last_enqueued_at: null,
    last_skipped_at: null,
    last_run: null,
  },
];

const JOBS: JobDefinition[] = [
  {
    id: 'core.reindex',
    module: 'core',
    description: 'Rebuilds the search index.',
    enabled: true,
    manual: true,
    payload_schema: { type: 'object', required: ['scope'], properties: { scope: { type: 'string', enum: ['all', 'assets'] } } },
    timeout_seconds: 600,
    max_attempts: 3,
    default_cron: null,
    schedule: null,
    last_run: null,
    active_run: null,
  },
];

function jobRun(overrides: Partial<JobRun> = {}): JobRun {
  return {
    id: 'jr1',
    job_id: 'core.reindex',
    schedule_key: null,
    status: 'failed',
    trigger: 'manual',
    triggered_by: null,
    attempt: 3,
    max_attempts: 3,
    retry_of: null,
    payload: {},
    result: null,
    error: 'database is locked',
    run_after: '2026-12-05T09:00:00Z',
    started_at: '2026-12-05T09:00:01Z',
    finished_at: '2026-12-05T09:00:02Z',
    duration_ms: 900,
    worker_id: 'w1',
    cancel_requested: false,
    created_at: '2026-12-05T09:00:00Z',
    links: {},
    ...overrides,
  };
}

const DELIVERY: EventDelivery = {
  id: 7,
  event_id: 70,
  event_name: 'asset.updated',
  event_at: '2026-12-05T08:00:00Z',
  payload: { asset_id: 'a1' },
  subscriber: 'webhooks.dispatch',
  status: 'dead',
  attempts: 8,
  next_attempt_at: null,
  last_error: 'HTTP 500',
  delivered_at: null,
};

function runnerStatus(alive: boolean): RunnerStatus {
  return {
    in_process: false,
    workers: [
      {
        id: 'w1',
        hostname: 'worker-1',
        pid: 42,
        version: '1.2.0',
        in_process: false,
        started_at: '2026-12-05T07:00:00Z',
        last_seen_at: '2026-12-05T10:00:00Z',
        concurrency: 4,
        running: 1,
        alive,
      },
    ],
    queue: { queued: 2, due: 1, running: 1, failed_24h: 3, oldest_due_at: null },
    outbox: { pending: 0, retrying: 0, dead: 1, oldest_pending_at: null },
  };
}

describe('JobsPage', () => {
  beforeAll(() => installResizeObserver());

  let fixture: ComponentFixture<JobsPage>;
  let api: Record<string, ReturnType<typeof vi.fn>>;
  let toast: MessageService;
  const perms = signal(new Set(['admin.jobs:read', 'admin.jobs:manage']));
  const el = () => fixture.nativeElement as HTMLElement;
  const doc = () => document.body;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };
  const click = async (root: ParentNode, testId: string) => {
    root.querySelector<HTMLElement>(`[data-testid="${testId}"] button`)!.click();
    await settle();
  };

  async function render(tab?: string, alive = true): Promise<void> {
    api = {
      jobs: vi.fn().mockResolvedValue({ items: JOBS }),
      schedules: vi.fn().mockResolvedValue({ items: SCHEDULES }),
      status: vi.fn().mockResolvedValue(runnerStatus(alive)),
      subscribers: vi.fn().mockResolvedValue({ items: [{ id: 'webhooks.dispatch', module: 'webhooks', pattern: '*', enabled: true }] }),
      runs: vi.fn().mockResolvedValue({ items: [jobRun(), jobRun({ id: 'jr2', status: 'running', error: null, attempt: 1 }), jobRun({ id: 'jr3', links: { connector_run_id: 'run-1' } })], total: 3, next_cursor: null }),
      run: vi.fn(),
      retry: vi.fn(),
      cancel: vi.fn(),
      trigger: vi.fn(),
      updateSchedule: vi.fn(),
      deliveries: vi.fn().mockResolvedValue({ items: [DELIVERY], total: 1, next_cursor: null }),
      retryDelivery: vi.fn(),
    };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        MessageService,
        { provide: JobsApi, useValue: api },
        { provide: MetaApi, useValue: { cron: () => Promise.resolve({ valid: true, error: null, next: [] }) } },
        { provide: Session, useValue: { loggedIn: () => true, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    toast = TestBed.inject(MessageService);
    fixture = TestBed.createComponent(JobsPage);
    if (tab) fixture.componentRef.setInput('tab', tab);
    await settle();
  }

  beforeEach(() => perms.set(new Set(['admin.jobs:read', 'admin.jobs:manage'])));
  afterEach(() => document.body.querySelectorAll('.p-dialog-mask, .p-drawer-mask').forEach((n) => n.remove()));

  describe('schedules', () => {
    it('lists schedules with next run; connector schedules are edited on the connector', async () => {
      await render();
      const job = el().querySelector('tr[data-schedule="job:core.purge_sessions"]')!;
      expect(job.textContent).toContain('0 3 * * *');
      expect(job.querySelector('p-toggleswitch')).not.toBeNull();
      expect(el().querySelector('[data-testid="schedule-edit-job:core.purge_sessions"]')).not.toBeNull();
      const conn = el().querySelector('tr[data-schedule="connector:tls-dmz"]')!;
      expect(conn.textContent).toContain('DMZ certificates');
      expect(conn.textContent).toContain('Edit on the connector');
      expect(conn.querySelector('p-toggleswitch')).toBeNull();
    });

    it('enables and disables a schedule', async () => {
      await render();
      api['updateSchedule'].mockResolvedValue({ ...SCHEDULES[0], enabled: false });
      el().querySelector<HTMLInputElement>('tr[data-schedule="job:core.purge_sessions"] p-toggleswitch input')!.click();
      await settle();
      expect(api['updateSchedule']).toHaveBeenCalledWith('job:core.purge_sessions', { enabled: false });
    });

    it('edits the cron expression and resets it to the default', async () => {
      await render();
      api['updateSchedule'].mockResolvedValue({ ...SCHEDULES[0], cron: '0 4 * * *' });
      await click(el(), 'schedule-edit-job:core.purge_sessions');
      const dialog = doc().querySelector('[data-testid="schedule-dialog"]')!;
      expect(dialog.textContent).toContain('Daily at 03:00');
      await click(doc(), 'schedule-save');
      expect(api['updateSchedule']).toHaveBeenCalledWith('job:core.purge_sessions', { cron: '0 3 * * *', timezone: 'UTC' }, { silent: true });
      await click(el(), 'schedule-edit-job:core.purge_sessions');
      await click(doc(), 'schedule-reset');
      expect(api['updateSchedule']).toHaveBeenLastCalledWith('job:core.purge_sessions', { cron: null }, { silent: true });
    });

    it('triggers a job with its payload form', async () => {
      await render();
      await click(el(), 'job-run-core.reindex');
      const dialog = doc().querySelector('[data-testid="trigger-dialog"]')!;
      expect(dialog.querySelector('[data-testid="payload-form"]')).not.toBeNull();
      await click(doc(), 'trigger-confirm');
      // `scope` is required: nothing is sent yet.
      expect(api['trigger']).not.toHaveBeenCalled();
      expect(dialog.textContent).toContain('This field is required.');
    });

    it('reports a job that is already active', async () => {
      await render();
      const { HttpErrorResponse } = await import('@angular/common/http');
      await click(el(), 'job-run-core.reindex');
      const cmp = fixture.componentInstance as unknown as { payloadModel: () => { control: (p: string) => { setValue: (v: unknown) => void } } };
      cmp.payloadModel().control('scope').setValue('all');
      api['trigger'].mockRejectedValue(new HttpErrorResponse({ status: 409, error: { type: 'x', title: 'Conflict', status: 409, run_id: 'jr9' } }));
      await click(doc(), 'trigger-confirm');
      expect(api['trigger']).toHaveBeenCalledWith('core.reindex', { scope: 'all' }, { silent: true });
      expect(doc().querySelector('[data-testid="trigger-dialog"]')!.textContent).toContain('This job is already queued or running.');
    });
  });

  describe('runs', () => {
    it('lists runs with status, attempts and errors; retry only for failed non-connector runs', async () => {
      await render('runs');
      expect(api['runs']).toHaveBeenCalledWith(expect.objectContaining({ job_id: null, status: null, cursor: null }), { silent: true });
      const failed = el().querySelector('tr[data-run="jr1"]')!;
      expect(failed.textContent).toContain('Failed');
      expect(failed.textContent).toContain('3/3');
      expect(failed.textContent).toContain('database is locked');
      expect(el().querySelector('[data-testid="job-retry-jr1"]')).not.toBeNull();
      expect(el().querySelector('[data-testid="job-retry-jr3"]')).toBeNull();
      expect(el().querySelector('[data-testid="job-retry-jr2"]')).toBeNull();
      expect(el().querySelector('[data-testid="job-cancel-jr2"]')).not.toBeNull();
    });

    it('retries a failed run and cancels a running one', async () => {
      await render('runs');
      api['retry'].mockResolvedValue(jobRun({ id: 'jr4', status: 'queued', retry_of: 'jr1' }));
      const add = vi.spyOn(toast, 'add');
      await click(el(), 'job-retry-jr1');
      expect(api['retry']).toHaveBeenCalledWith('jr1');
      expect(add).toHaveBeenCalledWith(expect.objectContaining({ summary: 'Job core.reindex queued again.' }));
      api['cancel'].mockResolvedValue(jobRun({ id: 'jr2', status: 'running', cancel_requested: true }));
      await click(el(), 'job-cancel-jr2');
      expect(api['cancel']).toHaveBeenCalledWith('jr2');
      expect(el().querySelector('tr[data-run="jr2"]')!.textContent).toContain('Cancellation requested');
    });

    it('hides retry and cancel without admin.jobs:manage', async () => {
      perms.set(new Set(['admin.jobs:read']));
      await render('runs');
      expect(el().querySelector('[data-testid="job-retry-jr1"]')).toBeNull();
      expect(el().querySelector('[data-testid="job-cancel-jr2"]')).toBeNull();
    });
  });

  describe('events and runners', () => {
    it('lists dead deliveries and retries one', async () => {
      await render('events');
      expect(api['deliveries']).toHaveBeenCalledWith(expect.objectContaining({ status: 'dead' }), { silent: true });
      const row = el().querySelector('tr[data-delivery="7"]')!;
      expect(row.textContent).toContain('asset.updated');
      expect(row.textContent).toContain('webhooks.dispatch');
      expect(row.textContent).toContain('HTTP 500');
      api['retryDelivery'].mockResolvedValue({ ...DELIVERY, status: 'pending' });
      await click(el(), 'delivery-retry-7');
      expect(api['retryDelivery']).toHaveBeenCalledWith(7);
      expect(el().querySelector('tr[data-delivery="7"]')).toBeNull();
    });

    it('shows runner numbers and workers', async () => {
      await render('runners');
      expect(el().querySelector('[data-testid="runner-numbers"]')!.textContent).toContain('3');
      expect(el().querySelector('[data-testid="worker-table"]')!.textContent).toContain('worker-1');
      expect(el().querySelector('[data-testid="runner-warning"]')).toBeNull();
    });

    it('warns when no runner is alive', async () => {
      await render(undefined, false);
      expect(el().querySelector('[data-testid="runner-warning"]')!.textContent).toContain('No job runner is alive');
    });
  });
});
