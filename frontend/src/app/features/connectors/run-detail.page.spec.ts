import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { ConnectorsApi } from '../../api/connectors.api';
import { DirectoryApi } from '../../api/directory.api';
import { ConnectorRun, Page, RunItem, RunLogLine } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { Session } from '../../core/auth/session.service';
import { I18n } from '../../core/i18n/i18n.service';
import { counts, problem, run } from './connector.fixture';
import { RunDetailPage } from './run-detail.page';

const ITEMS: RunItem[] = [
  {
    seq: 1,
    action: 'create',
    type_key: 'certificate',
    external_id: 'sha256:aa',
    asset: null,
    name: 'mail.example.ch',
    changes: { not_after: { old: null, new: '2027-01-01' } },
    relation: null,
    message: null,
  },
  {
    seq: 2,
    action: 'error',
    type_key: 'certificate',
    external_id: 'sha256:bb',
    asset: null,
    name: 'vpn.example.ch',
    changes: {},
    relation: null,
    message: 'handshake timed out',
  },
];

const LOG: RunLogLine[] = [
  { seq: 1, at: '2026-12-05T10:00:02Z', level: 'info', message: 'Connecting to mail.example.ch:443', external_id: null },
  { seq: 2, at: '2026-12-05T10:00:03Z', level: 'error', message: 'vpn.example.ch:443: handshake timed out', external_id: 'sha256:bb' },
];

describe('RunDetailPage', () => {
  let fixture: ComponentFixture<RunDetailPage>;
  let getRun: ReturnType<typeof vi.fn<() => Promise<ConnectorRun>>>;
  let runItems: ReturnType<typeof vi.fn<(id: string, q: unknown) => Promise<Page<RunItem>>>>;
  let runLog: ReturnType<typeof vi.fn<(id: string, q: unknown) => Promise<Page<RunLogLine>>>>;
  const el = () => fixture.nativeElement as HTMLElement;
  const q = (sel: string) => el().querySelector<HTMLElement>(sel);
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };

  async function render(r: ConnectorRun | HttpErrorResponse): Promise<void> {
    getRun = vi.fn<() => Promise<ConnectorRun>>();
    if (r instanceof HttpErrorResponse) getRun.mockRejectedValue(r);
    else getRun.mockResolvedValue(r);
    runItems = vi.fn<(id: string, q: unknown) => Promise<Page<RunItem>>>().mockResolvedValue({ items: ITEMS, total: 2, next_cursor: null });
    runLog = vi.fn<(id: string, q: unknown) => Promise<Page<RunLogLine>>>().mockResolvedValue({ items: LOG, total: 2, next_cursor: null });
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        MessageService,
        { provide: ConnectorsApi, useValue: { getRun, runItems, runLog, cancelRun: vi.fn() } },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [] }) } },
        { provide: DirectoryApi, useValue: {} },
        { provide: Session, useValue: { has: () => true } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(RunDetailPage);
    fixture.componentRef.setInput('id', 'tls-dmz');
    fixture.componentRef.setInput('runId', 'run-1');
    await settle();
  }

  afterEach(() => fixture?.destroy());

  it('shows status, timing, trigger, stale phase and the full counts', async () => {
    await render(run({ status: 'completed_with_errors', counts: counts({ seen: 2, created: 1, errors: 1 }), items_total: 2, log_total: 2 }));
    expect(q('[data-testid="run-status"]')!.textContent).toContain('Completed with errors');
    expect(el().textContent).toContain('Manual');
    expect(el().textContent).toContain('4.0 s');
    expect(q('[data-testid="stale-phase"]')!.textContent).toContain('Applied');
    const grid = q('[data-testid="run-counts-grid"]')!;
    expect(grid.querySelectorAll('[data-count]').length).toBe(15);
    expect(grid.querySelector('[data-count="created"]')!.textContent).toContain('1');
    expect(grid.querySelector('[data-count="errors"]')!.classList).toContain('bad');
    expect(q('[data-testid="dry-run-banner"]')).toBeNull();
    expect(q('[data-testid="run-cancel"]')).toBeNull();
  });

  it('lists the items with their action, changes and messages', async () => {
    await render(run({ items_total: 2 }));
    const rows = el().querySelectorAll('[data-testid="run-items"] tr[data-action]');
    expect(rows.length).toBe(2);
    expect(rows[0].textContent).toContain('Create');
    expect(rows[0].textContent).toContain('mail.example.ch');
    expect(rows[0].textContent).toContain('2027-01-01');
    expect(rows[1].getAttribute('data-action')).toBe('error');
    expect(rows[1].textContent).toContain('handshake timed out');
    expect(runItems).toHaveBeenCalledWith('run-1', { action: null, limit: expect.any(Number), cursor: null }, { silent: true });
  });

  it('shows the per-run log', async () => {
    await render(run({ log_total: 2 }));
    const log = q('[data-testid="run-log"]')!;
    expect(log.querySelectorAll('li').length).toBe(2);
    expect(log.textContent).toContain('Connecting to mail.example.ch:443');
    expect(runLog).toHaveBeenCalledWith('run-1', { level: 'info', limit: 200, cursor: null }, { silent: true });
  });

  it('presents a dry run as planned changes', async () => {
    await render(run({ dry_run: true, items_total: 2 }));
    expect(q('[data-testid="dry-run-banner"]')!.textContent).toContain('nothing was written');
    expect(q('[data-testid="run-dry"]')).not.toBeNull();
    expect(el().textContent).toContain('Planned changes');
    expect(el().querySelector('h1')!.textContent).toContain('Dry run');
  });

  it('shows the error and failed scopes of a failed run', async () => {
    await render(run({ status: 'failed', error: 'DNS lookup failed', failed_scopes: [{ key: 'vpn.example.ch:443', message: 'timeout' }], stale_phase: 'skipped_failed' }));
    expect(q('[data-testid="run-error"]')!.textContent).toContain('DNS lookup failed');
    expect(q('[data-testid="failed-scopes"]')!.textContent).toContain('vpn.example.ch:443');
    expect(q('[data-testid="stale-phase"]')!.textContent).toContain('Skipped (failed scopes)');
  });

  it('offers cancel while the run is active and polls', async () => {
    await render(run({ status: 'running', finished_at: null, duration_ms: null }));
    expect(q('[data-testid="run-cancel"]')).not.toBeNull();
    expect(q('[data-testid="run-status"]')!.textContent).toContain('Running');
  });

  it('reports a missing run', async () => {
    await render(problem(404));
    expect(el().textContent).toContain('Run not found.');
  });
});
