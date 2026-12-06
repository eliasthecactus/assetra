import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { provideZonelessChangeDetection, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { ConfirmationService, MessageService } from 'primeng/api';
import { providePrimeNG } from 'primeng/config';
import { MetaApi } from '../../api/auth.api';
import { ConfigApi } from '../../api/config.api';
import { ConnectorsApi } from '../../api/connectors.api';
import { DirectoryApi } from '../../api/directory.api';
import { JobsApi } from '../../api/jobs.api';
import { ConnectorInstance, ConnectorLink } from '../../api/models';
import { TypesApi } from '../../api/types.api';
import { Session } from '../../core/auth/session.service';
import { configStatus } from '../../core/config-status.fixture';
import { I18n } from '../../core/i18n/i18n.service';
import { connector, problem, run, runSummary, TLS_KIND } from './connector.fixture';
import { ConnectorDetailPage } from './connector-detail.page';
import { installResizeObserver } from '../../ui/resize-observer.fixture';

const LINK: ConnectorLink = {
  connector: { id: 'tls-dmz', name: 'DMZ certificates', kind: 'conn_tls', enabled: true, kind_available: true },
  asset: { id: 'a1', name: 'mail.example.ch', type_key: 'certificate', status: 'in_use', deleted: false },
  type_key: 'certificate',
  external_id: 'sha256:aa',
  first_seen_at: '2026-12-01T10:00:00Z',
  last_seen_at: '2026-12-05T10:00:00Z',
  last_seen_run_id: 'run-1',
  missed_runs: 2,
  stale: true,
  stale_since: '2026-12-04T10:00:00Z',
  scope_keys: [],
  context: {},
  supports_refresh: true,
};

describe('ConnectorDetailPage', () => {
  let fixture: ComponentFixture<ConnectorDetailPage>;
  let api: Record<string, ReturnType<typeof vi.fn>>;
  const perms = signal(new Set(['connectors:read', 'connectors:manage', 'connectors:run']));
  const el = () => fixture.nativeElement as HTMLElement;
  const settle = async () => {
    await fixture.whenStable();
    await new Promise((r) => setTimeout(r));
    await fixture.whenStable();
  };
  const click = async (testId: string) => {
    el().querySelector<HTMLElement>(`[data-testid="${testId}"] button`)!.click();
    await settle();
  };

  async function render(c: ConnectorInstance | ReturnType<typeof problem>, inputs: Record<string, string> = {}): Promise<void> {
    api = {
      get: c instanceof Error || 'headers' in c ? vi.fn().mockRejectedValue(c) : vi.fn().mockResolvedValue(c),
      kind: vi.fn().mockResolvedValue(TLS_KIND),
      run: vi.fn(),
      cancelRun: vi.fn(),
      test: vi.fn(),
      getRun: vi.fn(),
      runs: vi.fn().mockResolvedValue({ items: [run(), run({ id: 'run-0', dry_run: true })], total: 2, next_cursor: null }),
      links: vi.fn().mockResolvedValue({ items: [LINK], total: 1, next_cursor: null }),
    };
    TestBed.configureTestingModule({
      providers: [
        provideZonelessChangeDetection(),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        providePrimeNG({ theme: 'none' }),
        ConfirmationService,
        MessageService,
        { provide: ConnectorsApi, useValue: api },
        { provide: ConfigApi, useValue: { status: () => Promise.resolve(configStatus()) } },
        { provide: JobsApi, useValue: { status: () => Promise.resolve({ in_process: true, workers: [] }) } },
        { provide: TypesApi, useValue: { list: () => Promise.resolve({ items: [] }) } },
        { provide: DirectoryApi, useValue: {} },
        { provide: MetaApi, useValue: { cron: () => Promise.resolve({ valid: true, error: null, next: [] }) } },
        { provide: Session, useValue: { loggedIn: () => true, has: (...p: string[]) => p.every((x) => perms().has(x)) } },
      ],
    });
    TestBed.inject(I18n).setLang('en');
    fixture = TestBed.createComponent(ConnectorDetailPage);
    fixture.componentRef.setInput('id', 'tls-dmz');
    for (const [k, v] of Object.entries(inputs)) fixture.componentRef.setInput(k, v);
    await settle();
  }

  beforeAll(() => installResizeObserver());
  beforeEach(() => perms.set(new Set(['connectors:read', 'connectors:manage', 'connectors:run'])));
  afterEach(() => fixture?.destroy());

  it('shows the overview: last run, schedule, what the kind writes and outbound connections', async () => {
    await render(connector());
    expect(el().querySelector('[data-testid="connector-title"]')!.textContent).toContain('DMZ certificates');
    expect(el().querySelector('[data-testid="last-run"]')!.textContent).toContain('Succeeded');
    expect(el().textContent).toContain('0 */6 * * *');
    expect(el().textContent).toContain('Certificate');
    expect(el().textContent).toContain('serial');
    expect(el().querySelector('[data-testid="outbound"]')!.textContent).toContain('mail.example.ch:443');
    expect(api['kind']).toHaveBeenCalledWith('conn_tls', { silent: true });
  });

  it('runs now and reloads', async () => {
    await render(connector());
    api['run'].mockResolvedValue(run({ id: 'run-2', status: 'queued' }));
    await click('connector-run');
    expect(api['run']).toHaveBeenCalledWith('tls-dmz', { dry_run: false }, { silent: true });
    expect(api['get']).toHaveBeenCalledTimes(2);
  });

  it('opens the planned changes after a dry run', async () => {
    await render(connector());
    api['run'].mockResolvedValue(run({ id: 'run-3', status: 'queued', dry_run: true }));
    const navigate = vi.spyOn(TestBed.inject(Router), 'navigate').mockResolvedValue(true);
    await click('connector-dry-run');
    expect(navigate).toHaveBeenCalledWith(['/connectors', 'tls-dmz', 'runs', 'run-3']);
  });

  it('shows the active run and cancels it', async () => {
    await render(connector({ active_run: runSummary({ id: 'run-7', status: 'running', finished_at: null }) }));
    expect(el().querySelector('[data-testid="active-run"]')!.textContent).toContain('Running');
    expect(el().querySelector('[data-testid="connector-run"]')).toBeNull();
    api['cancelRun'].mockResolvedValue(run({ id: 'run-7', status: 'running' }));
    await click('connector-cancel');
    expect(api['cancelRun']).toHaveBeenCalledWith('run-7');
  });

  it('tests the stored connector', async () => {
    await render(connector());
    api['test'].mockResolvedValue({ ok: true, message: 'Handshake OK', duration_ms: 12, details: [] });
    await click('connector-test-stored');
    expect(api['test']).toHaveBeenCalledWith('tls-dmz', {});
    expect(el().querySelector('[data-testid="connector-test-result"]')!.textContent).toContain('Handshake OK');
  });

  it('lists the run history on the runs tab', async () => {
    await render(connector(), { tab: 'runs' });
    expect(api['runs']).toHaveBeenCalledWith('tls-dmz', { status: null, dry_run: null, limit: expect.any(Number), cursor: null });
    const rows = el().querySelectorAll('[data-testid="run-table"] tr[data-run]');
    expect(rows.length).toBe(2);
    expect(rows[1].querySelector('[data-testid="run-dry"]')).not.toBeNull();
  });

  it('lists stale objects from the ?stale preset', async () => {
    await render(connector({ stats: { links: 1, stale: 1, open_proposals: 0 } }), { tab: 'objects', stale: 'true' });
    expect(api['links']).toHaveBeenCalledWith('tls-dmz', expect.objectContaining({ stale: true }));
    const table = el().querySelector('[data-testid="link-table"]')!;
    expect(table.textContent).toContain('mail.example.ch');
    expect(table.textContent).toContain('Stale');
  });

  it('hides the settings tab and actions without permissions', async () => {
    perms.set(new Set(['connectors:read']));
    await render(connector(), { tab: 'settings' });
    expect(el().querySelector('[data-testid="tab-settings"]')).toBeNull();
    expect(el().querySelector('[data-testid="connector-run"]')).toBeNull();
    expect(el().querySelector('[data-testid="connector-test-stored"]')).toBeNull();
  });

  it('reports a missing connector', async () => {
    await render(problem(404));
    expect(el().textContent).toContain('Connector not found');
  });
});
